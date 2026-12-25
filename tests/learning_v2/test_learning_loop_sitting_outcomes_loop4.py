"""LEARN-LOOP LOOP-4: ``record-outcome`` and the ``blind_sitting_outcome`` row.

Hermetic: synthetic blind folders and records in ``tmp_path``. Nothing reads the live rating folder or the live
Learning records, and nothing contacts the gateway, a backend or a GPU.
"""

from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from src.learning import learning_digest as ld
from src.learning import sitting_outcomes as so
from src.learning.learning_analytics import LearningAnalytics
from src.learning.learning_record import SITTING_OUTCOME_KIND, LearningRecordWriter
from src.learning.recommendation_engine import RecommendationEngine
from src.video.video_eval_rating_task import (
    OutcomeRefused,
    RatingSpec,
    apply_answers,
    load_rating_specs,
    register_rating_task,
    sitting_outcome,
    validate_spec,
)
from src.video.video_eval_ratings_store import RATING_COLUMNS, render_csv
from tools.rating_inbox import outcome_of, write_outcome
from tools.review_gateway_rating import main

PAIR_COLUMNS = ("fidelity_better", "stability_better", "motion_better")
ARMS = {"A": "arm_one", "B": "arm_two"}


def _spec(folder: Path, task_id: str) -> RatingSpec:
    for _path, spec, _error in load_rating_specs(folder):
        if spec is not None and spec.task_id == task_id:
            return spec
    raise AssertionError(f"no {task_id}")


def _lines(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# -- fixtures: one blind folder per adapter -----------------------------------------------------------------------


WRITTEN = (
    "--pass-rule",
    "win: A; need: most; tie: neither",
    "--pilot-note",
    "opened: one, two; seen: both fine",
)


def _pairs(tmp_path: Path, *, swap: bool = False) -> tuple[Path, RatingSpec]:
    """Two pairs; ``swap`` flips which arm is clip A in the second pair."""

    root = tmp_path / "blind_pairs"
    root.mkdir(parents=True, exist_ok=True)
    rows = ["pair,case_id," + "clip_a,clip_b," + ",".join(PAIR_COLUMNS) + ",notes"]
    key = {}
    for number, pair in enumerate(("p01", "p02")):
        for letter in "AB":
            (root / f"{pair}_{letter}.mp4").write_bytes(b"clip" + pair.encode() + letter.encode())
        rows.append(f"{pair},case_{pair},{pair}_A.mp4,{pair}_B.mp4,,,,")
        key[f"case_{pair}"] = {"A": ARMS["B"], "B": ARMS["A"]} if swap and number else dict(ARMS)
    (root / "pairwise.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
    (root / "pairwise_key.json").write_text(json.dumps({"key": key}), encoding="utf-8")
    folder = tmp_path / "registry"
    assert (
        main(
            [
                "--folder",
                str(folder),
                "pairs",
                str(root),
                "--task-id",
                "pairs-1",
                "--title",
                "Pairs one",
                "--on-purpose",
                "none",
                "--no-prompt",
                "made-up clips",
                *WRITTEN,
            ]
        )
        == 0
    )
    return folder, _spec(folder, "pairs-1")


def _answer_pairs(spec: RatingSpec, picks: dict[str, dict[str, str]]) -> None:
    answers = [
        {"item_id": item, "clip_id": "", "values": values, "notes": ""}
        for item, values in picks.items()
    ]
    apply_answers(spec, answers)


ALL_A = dict.fromkeys(PAIR_COLUMNS, "A")
ALL_B = dict.fromkeys(PAIR_COLUMNS, "B")


def _ranking(tmp_path: Path) -> tuple[Path, RatingSpec]:
    root = tmp_path / "blind_rank"
    root.mkdir(parents=True, exist_ok=True)
    (root / "ranking_key.json").write_text(
        json.dumps({"key": {"p01": {"A": "ltx", "B": "svi", "C": "plain"}}}), encoding="utf-8"
    )
    clips = []
    for letter in "ABC":
        (root / f"p01_{letter}.mp4").write_bytes(b"clip" + letter.encode())
        clips.append({"clip_id": letter, "label": letter, "path": f"p01_{letter}.mp4"})
    folder = tmp_path / "registry"
    register_rating_task(
        {
            "schema": "stablenew.rating-set.v1",
            "task_id": "rank-1",
            "title": "Rank one",
            "kind": "ranking",
            "created_at": "2026-12-01T00:00:00+00:00",
            "root": str(root),
            "criteria": [
                {"criterion_id": "overall", "label": "Overall", "type": "rank", "required": True}
            ],
            "items": [{"item_id": "p01", "clips": clips}],
            "result": {"adapter": "ranking_csv", "sheet": "ranking.csv", "key": "ranking_key.json"},
        },
        folder,
    )
    return folder, _spec(folder, "rank-1")


def _scores(tmp_path: Path, *, bound: str | None = None) -> tuple[Path, RatingSpec]:
    run = tmp_path / "run"
    run.mkdir(parents=True, exist_ok=True)
    (run / "run.json").write_text(
        json.dumps({"cases": [{"case_id": "case_one", "prompt": "placeholder"}]}), encoding="utf-8"
    )
    (run / "ratings.csv").write_bytes(render_csv(RATING_COLUMNS, []).encode("utf-8"))
    root = tmp_path / "blind_scores"
    (root / "clips").mkdir(parents=True)
    clips = {}
    for letter, arm in (("A", "arm_one"), ("B", "arm_two")):
        data = b"clip" + letter.encode()
        (root / "clips" / f"c01_{letter}.mp4").write_bytes(data)
        clips[f"c01_{letter}"] = {
            "case_id": "case_one",
            "arm_id": arm,
            "job_id": f"job{letter}",
            "artifact_sha256": hashlib.sha256(data).hexdigest(),
        }
    (root / "rating_key.json").write_text(
        json.dumps({"run_dir": str(run), "clips": clips}), encoding="utf-8"
    )
    folder = tmp_path / "registry"
    assert (
        main(
            [
                "--folder",
                str(folder),
                "scores",
                str(root),
                "--task-id",
                "scores-1",
                "--title",
                "Scores one",
                "--on-purpose",
                "none",
                "--no-prompt",
                "made-up clips",
                *WRITTEN,
            ]
        )
        == 0
    )
    return folder, _spec(folder, "scores-1")


def _score_answers(spec: RatingSpec, one: str, two: str) -> list[dict[str, Any]]:
    options = {
        c["criterion_id"]: c["options"][0]["value"] for c in spec.criteria if c["type"] == "enum"
    }
    answers = []
    for letter, score in (("A", one), ("B", two)):
        values = {
            "source_fidelity_1_to_5": score,
            "subject_stability_1_to_5": score,
            **options,
        }
        answers.append({"item_id": "c01", "clip_id": letter, "values": values, "notes": ""})
    return answers


def _choice(tmp_path: Path) -> tuple[Path, RatingSpec]:
    folder = tmp_path / "registry"
    root = tmp_path / "choice_root"
    root.mkdir(parents=True, exist_ok=True)
    register_rating_task(
        {
            "schema": "stablenew.rating-set.v1",
            "task_id": "pick-1",
            "title": "Pick one",
            "kind": "choice",
            "created_at": "2026-12-01T00:00:00+00:00",
            "root": str(root),
            "criteria": [
                {
                    "criterion_id": "pick",
                    "label": "Pick one",
                    "type": "enum",
                    "required": True,
                    "options": [
                        {"value": "x8", "label": "8 steps"},
                        {"value": "x12", "label": "12 steps"},
                    ],
                }
            ],
            "items": [{"item_id": "q1", "context": "Which next?"}],
            "result": {"adapter": "answer_file", "path": str(root / "answers.json")},
        },
        folder,
    )
    return folder, _spec(folder, "pick-1")


# -- the outcome ---------------------------------------------------------------------------------------------------


def test_a_rated_pairs_sitting_names_each_arms_wins_and_a_counted_verdict(tmp_path: Path) -> None:
    _folder, spec = _pairs(tmp_path)
    _answer_pairs(spec, {"p01": ALL_A, "p02": {**ALL_A, "motion_better": "tie"}})

    outcome = sitting_outcome(spec)

    assert outcome["media"] == "video" and outcome["items"] == 2
    assert [a["arm"] for a in outcome["arms"]] == ["arm_one", "arm_two"]
    by_name = {c["criterion"]: c for c in outcome["criteria"]}
    assert by_name["fidelity_better"]["per_arm"] == {"arm_one": {"wins": 2}, "arm_two": {"wins": 0}}
    assert by_name["motion_better"]["ties"] == 1
    assert by_name["motion_better"]["leader"] == "arm_one"
    assert outcome["verdict"] == {"code": "ahead", "leader": "arm_one", "measured": 3, "led": 3}


def test_the_arm_comes_from_the_key_not_from_the_clip_letter(tmp_path: Path) -> None:
    _folder, spec = _pairs(tmp_path, swap=True)
    # Clip A wins both pairs, but in the second pair clip A is arm_two.
    _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_A})

    outcome = sitting_outcome(spec)

    assert outcome["verdict"]["code"] == "level"
    assert {c["leader"] for c in outcome["criteria"]} == {""}


def test_a_split_sitting_is_mixed_and_a_ranking_names_mean_places(tmp_path: Path) -> None:
    _folder, spec = _pairs(tmp_path)
    _answer_pairs(
        spec,
        {
            "p01": {"fidelity_better": "A", "stability_better": "B", "motion_better": "A"},
            "p02": {"fidelity_better": "A", "stability_better": "B", "motion_better": "A"},
        },
    )
    assert sitting_outcome(spec)["verdict"] == {
        "code": "mixed",
        "leader": "",
        "measured": 3,
        "led": 3,
    }

    _folder, ranked = _ranking(tmp_path / "second")
    apply_answers(
        ranked, [{"item_id": "p01", "clip_id": "", "values": {"overall": "B>A=C"}, "notes": ""}]
    )
    outcome = sitting_outcome(ranked)
    [criterion] = outcome["criteria"]
    assert criterion["per_arm"]["svi"]["mean_place"] == 1.0
    assert criterion["per_arm"]["ltx"]["mean_place"] == 2.5
    assert criterion["leader"] == "svi"
    assert outcome["verdict"]["leader"] == "svi"


def test_a_scores_sitting_keeps_each_arms_jobs_and_means(tmp_path: Path) -> None:
    _folder, spec = _scores(tmp_path)
    apply_answers(spec, _score_answers(spec, "4", "2"))

    outcome = sitting_outcome(spec)

    assert [(a["arm"], a["jobs"]) for a in outcome["arms"]] == [
        ("arm_one", ["jobA"]),
        ("arm_two", ["jobB"]),
    ]
    first = outcome["criteria"][0]
    assert first["per_arm"]["arm_one"] == {"n": 1, "mean": 4.0}
    assert outcome["verdict"]["code"] == "ahead" and outcome["verdict"]["leader"] == "arm_one"


def test_a_question_records_the_pick_and_no_arms(tmp_path: Path) -> None:
    _folder, spec = _choice(tmp_path)
    apply_answers(spec, [{"item_id": "q1", "clip_id": "", "values": {"pick": "x12"}, "notes": ""}])

    outcome = sitting_outcome(spec)

    assert outcome["verdict"] == {"code": "picked"} and outcome["arms"] == []
    assert outcome["criteria"][0]["picked_label"] == "12 steps"
    assert outcome["media"] == "image"


# -- what is never invented ----------------------------------------------------------------------------------------


def test_an_unrated_sitting_has_no_outcome(tmp_path: Path) -> None:
    _folder, spec = _pairs(tmp_path)

    with pytest.raises(OutcomeRefused, match="not rated yet"):
        sitting_outcome(spec)


def test_a_partly_rated_sitting_has_no_outcome(tmp_path: Path) -> None:
    folder, spec = _pairs(tmp_path)
    sheet = spec.result_path("sheet")
    text = sheet.read_text(encoding="utf-8").replace(
        "p01,case_p01,p01_A.mp4,p01_B.mp4,,,,", "p01,case_p01,p01_A.mp4,p01_B.mp4,A,A,A,"
    )
    sheet.write_text(text, encoding="utf-8")  # pair 1 rated at the desk, pair 2 not

    with pytest.raises(OutcomeRefused, match="3 of 6"):
        sitting_outcome(spec)
    records = tmp_path / "records.jsonl"
    with pytest.raises(OutcomeRefused):
        so.record_outcome(spec, records)
    assert not records.exists()
    assert folder.exists()


def test_a_score_missing_for_one_clip_has_no_outcome(tmp_path: Path) -> None:
    _folder, spec = _scores(tmp_path)
    apply_answers(spec, _score_answers(spec, "4", "2"))
    ratings = spec.result_path("ratings")
    lines = ratings.read_text(encoding="utf-8").splitlines()
    ratings.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")  # one clip's row is gone

    with pytest.raises(OutcomeRefused, match="not rated yet"):
        sitting_outcome(spec)


def test_a_value_the_sitting_did_not_ask_for_is_refused(tmp_path: Path) -> None:
    _folder, spec = _pairs(tmp_path)
    _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_A})
    sheet = spec.result_path("sheet")
    sheet.write_text(
        sheet.read_text(encoding="utf-8").replace(",A,A,A", ",Z,A,A", 1), encoding="utf-8"
    )

    with pytest.raises(OutcomeRefused, match="not a value"):
        sitting_outcome(spec)


def test_a_missing_or_mismatched_key_is_refused(tmp_path: Path) -> None:
    _folder, spec = _pairs(tmp_path)
    _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_A})
    key = spec.result_path("key")
    document = json.loads(key.read_text(encoding="utf-8"))
    del document["key"]["case_p02"]
    key.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(OutcomeRefused, match="key"):
        sitting_outcome(spec)

    key.unlink()
    with pytest.raises(OutcomeRefused, match="key"):
        sitting_outcome(spec)


def test_a_key_naming_one_arm_has_nothing_to_compare(tmp_path: Path) -> None:
    _folder, spec = _pairs(tmp_path)
    _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_A})
    key = spec.result_path("key")
    key.write_text(
        json.dumps({"key": {f"case_{p}": {"A": "same", "B": "same"} for p in ("p01", "p02")}}),
        encoding="utf-8",
    )

    with pytest.raises(OutcomeRefused, match="fewer than two arms"):
        sitting_outcome(spec)


def test_a_rating_bound_to_other_bytes_than_the_key_is_refused(tmp_path: Path) -> None:
    _folder, spec = _scores(tmp_path)
    apply_answers(spec, _score_answers(spec, "4", "2"))
    ratings = spec.result_path("ratings")
    first = hashlib.sha256(b"clipA").hexdigest()
    ratings.write_text(
        ratings.read_text(encoding="utf-8").replace(first, "f" * 64), encoding="utf-8"
    )

    with pytest.raises(OutcomeRefused, match="other bytes"):
        sitting_outcome(spec)


def test_a_sitting_without_a_key_file_in_its_registration_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir(parents=True, exist_ok=True)
    spec = validate_spec(
        {
            "schema": "stablenew.rating-set.v1",
            "task_id": "nokey-1",
            "title": "No key",
            "kind": "pairs",
            "created_at": "2026-12-01T00:00:00+00:00",
            "root": str(root),
            "criteria": [
                {"criterion_id": "better", "label": "Better", "type": "choice", "required": True}
            ],
            "items": [
                {
                    "item_id": "p01",
                    "clips": [
                        {"clip_id": "A", "label": "A", "path": "a.mp4"},
                        {"clip_id": "B", "label": "B", "path": "b.mp4"},
                    ],
                }
            ],
            "result": {"adapter": "answer_file", "path": str(root / "answers.json")},
        }
    )
    (root / "answers.json").write_text(
        json.dumps(
            {
                "task_id": "nokey-1",
                "answers": [{"item_id": "p01", "clip_id": "", "values": {"better": "A"}}],
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(OutcomeRefused, match="no key"):
        sitting_outcome(spec)


def test_a_sitting_that_writes_its_own_record_has_no_outcome_row(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir(parents=True, exist_ok=True)
    spec = validate_spec(
        {
            "schema": "stablenew.rating-set.v1",
            "task_id": "rs-1",
            "title": "Rate lane",
            "kind": "scores",
            "created_at": "2026-12-01T00:00:00+00:00",
            "root": str(root),
            "criteria": [
                {"criterion_id": "overall", "label": "Overall", "type": "score", "required": True}
            ],
            "items": [
                {"item_id": "i1", "clips": [{"clip_id": "A", "label": "A", "path": "a.png"}]}
            ],
            "result": {
                "adapter": "review_scores",
                "records": str(root / "r.jsonl"),
                "index": str(root / "i.json"),
            },
        }
    )

    with pytest.raises(OutcomeRefused, match="their own record"):
        sitting_outcome(spec)


# -- learning_rating sittings (the owner's Learning sittings) --------------------------------------------------------


def _learning_sitting(tmp_path: Path, scores: dict[str, int | None]) -> tuple[RatingSpec, Path]:
    """Two pictures per arm; ``scores`` is image name -> saved overall rating (``None``: not rated)."""

    root = tmp_path / "learn"
    root.mkdir(parents=True, exist_ok=True)
    records = root / "records.jsonl"
    items, key, clips = {}, {}, []
    for number, (name, score) in enumerate(scores.items()):
        item_id = f"i{number}"
        image = root / f"{name}.png"
        image.write_bytes(name.encode())
        items[item_id] = {
            "sha256": hashlib.sha256(name.encode()).hexdigest(),
            "image_ref": str(image),
        }
        key[item_id] = {"A": "value_low" if number % 2 == 0 else "value_high"}
        clips.append(
            {"item_id": item_id, "clips": [{"clip_id": "A", "label": "A", "path": f"{name}.png"}]}
        )
        if score is not None:
            row = {
                "run_id": f"r{number}",
                "timestamp": "2026-12-01T00:00:00",
                "metadata": {
                    "record_kind": "learning_experiment_rating",
                    "experiment_id": "exp-learn",
                    "image_path": str(image),
                    "user_rating_raw": score,
                },
            }
            with records.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(row) + "\n")
    (root / "index.json").write_text(
        json.dumps(
            {
                "schema": "stablenew.learning-rating-index.v1",
                "task_id": "learn-1",
                "experiment_id": "exp-learn",
                "store_root": str(root),
                "stored_snapshot": "",
                "items": items,
            }
        ),
        encoding="utf-8",
    )
    (root / "key.json").write_text(json.dumps({"key": key}), encoding="utf-8")
    spec = validate_spec(
        {
            "schema": "stablenew.rating-set.v1",
            "task_id": "learn-1",
            "title": "Learning test",
            "kind": "scores",
            "created_at": "2026-12-01T00:00:00+00:00",
            "root": str(root),
            "criteria": [
                {"criterion_id": "overall", "label": "Overall", "type": "score", "required": True}
            ],
            "items": clips,
            "result": {
                "adapter": "learning_rating",
                "records": str(records),
                "index": "index.json",
                "key": "key.json",
            },
        }
    )
    return spec, records


def test_a_rated_learning_sitting_reports_each_value_and_its_experiment(tmp_path: Path) -> None:
    spec, _records = _learning_sitting(tmp_path, {"a": 4, "b": 2, "c": 5, "d": 3})

    outcome = sitting_outcome(spec)

    assert outcome["media"] == "image" and outcome["source"] == {"experiment_id": "exp-learn"}
    [criterion] = outcome["criteria"]
    assert criterion["per_arm"]["value_low"] == {"n": 2, "mean": 4.5}
    assert criterion["per_arm"]["value_high"] == {"n": 2, "mean": 2.5}
    assert outcome["verdict"]["leader"] == "value_low"


def test_a_learning_sitting_with_an_unrated_picture_has_no_outcome(tmp_path: Path) -> None:
    spec, records = _learning_sitting(tmp_path, {"a": 4, "b": 2, "c": 5, "d": None})
    target = tmp_path / "target.jsonl"

    with pytest.raises(OutcomeRefused, match="not rated yet"):
        so.record_outcome(spec, target)

    assert not target.exists()
    assert len(_lines(records)) == 3


# -- recording: one row, idempotent --------------------------------------------------------------------------------


def test_recording_writes_one_row_and_a_second_run_writes_nothing(tmp_path: Path) -> None:
    _folder, spec = _pairs(tmp_path)
    _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_A})
    records = tmp_path / "records.jsonl"

    first = so.record_outcome(spec, records, supports="workflow:wan_a14b@1.0.0")
    before = records.read_bytes()
    second = so.record_outcome(spec, records)
    third = so.record_outcome(spec, records, supports="workflow:other@2")

    assert (first.status, second.status, third.status) == (so.RECORDED, so.UNCHANGED, so.UNCHANGED)
    assert records.read_bytes() == before
    [row] = _lines(records)
    metadata = row["metadata"]
    assert metadata["record_kind"] == SITTING_OUTCOME_KIND
    assert metadata["supports"] == "workflow:wan_a14b@1.0.0"
    assert "supports was not applied" not in second.message
    assert "--supports was not applied" in third.message


def test_a_dry_run_writes_nothing(tmp_path: Path) -> None:
    _folder, spec = _pairs(tmp_path)
    _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_A})
    records = tmp_path / "records.jsonl"

    result = so.record_outcome(spec, records, dry_run=True)

    assert result.status == so.WOULD_RECORD and not records.exists()


def test_a_result_that_changed_after_recording_is_refused_and_not_appended(tmp_path: Path) -> None:
    _folder, spec = _pairs(tmp_path)
    _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_A})
    records = tmp_path / "records.jsonl"
    so.record_outcome(spec, records)
    sheet = spec.result_path("sheet")
    sheet.write_text(
        sheet.read_text(encoding="utf-8").replace(",A,A,A", ",B,A,A", 1), encoding="utf-8"
    )

    with pytest.raises(so.OutcomeNotRecorded, match="append-only"):
        so.record_outcome(spec, records)

    assert len(_lines(records)) == 1


def test_a_failed_append_is_reported_not_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _folder, spec = _pairs(tmp_path)
    _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_A})
    monkeypatch.setattr(LearningRecordWriter, "append_record", lambda self, record: False)

    with pytest.raises(so.OutcomeNotRecorded, match="could not be written"):
        so.record_outcome(spec, tmp_path / "records.jsonl")


@pytest.mark.parametrize("bad", ["a b", "C:/x", "profile:", "default", "profile:" + "x" * 101])
def test_supports_is_a_profile_or_workflow_ref_only(bad: str) -> None:
    with pytest.raises(so.OutcomeNotRecorded):
        so.check_supports(bad)


# -- video isolation (invariant 8a) and the readers that must ignore the row ---------------------------------------


def _image_rows() -> list[dict[str, Any]]:
    rows = []
    for index, (cfg, rating) in enumerate(((5.0, 2), (7.0, 4), (9.0, 3))):
        for repeat in range(2):
            rows.append(
                {
                    "run_id": f"img-{index}-{repeat}",
                    "timestamp": "2026-03-10T21:00:00",
                    "primary_sampler": "Euler a",
                    "primary_scheduler": "normal",
                    "primary_steps": 20,
                    "primary_cfg_scale": cfg,
                    "base_config": {"prompt": "portrait", "stage": "txt2img"},
                    "metadata": {
                        "record_kind": "learning_experiment_rating",
                        "experiment_id": "image-exp",
                        "experiment_name": "image-exp",
                        "variable_under_test": "CFG Scale",
                        "variant_value": cfg,
                        "user_rating": rating,
                        "image_path": f"img_{index}_{repeat}.png",
                        "stage": "txt2img",
                        "frozen_experiment": {
                            "snapshot": {"experiment_id": "image-exp"},
                            "executed_config": {
                                "txt2img": {"model": "m", "steps": 20, "cfg_scale": cfg}
                            },
                        },
                    },
                }
            )
    return rows


def test_a_video_outcome_sits_under_its_own_key_with_no_image_rating_keys(tmp_path: Path) -> None:
    _folder, spec = _pairs(tmp_path)
    _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_A})
    records = tmp_path / "records.jsonl"
    so.record_outcome(spec, records)

    [row] = _lines(records)
    metadata = row["metadata"]

    assert so.VIDEO_KEY in metadata and so.IMAGE_KEY not in metadata
    for forbidden in (
        "user_rating",
        "user_rating_raw",
        "image_path",
        "experiment_id",
        "variant_value",
    ):
        assert forbidden not in metadata
    assert row["primary_model"] == "" and row["variant_configs"] == []


def test_an_image_outcome_uses_the_image_key(tmp_path: Path) -> None:
    spec, _ = _learning_sitting(tmp_path, {"a": 4, "b": 2, "c": 5, "d": 3})
    records = tmp_path / "target.jsonl"
    so.record_outcome(spec, records)

    [row] = _lines(records)
    assert so.IMAGE_KEY in row["metadata"] and so.VIDEO_KEY not in row["metadata"]
    assert (
        "experiment_id" not in row["metadata"]
    )  # only nested under the outcome, never a rating key


def test_the_engine_analytics_and_rating_readers_ignore_the_outcome_row(tmp_path: Path) -> None:
    path = tmp_path / "learning_records.jsonl"
    with path.open("w", encoding="utf-8") as stream:
        for row in _image_rows():
            stream.write(json.dumps(row) + "\n")
    writer = LearningRecordWriter(path)
    before_engine = RecommendationEngine(path).recommend("portrait", "txt2img")
    before = (
        writer.get_ratings_for_experiment("image-exp"),
        writer.get_rating_details_for_experiment("image-exp"),
        LearningAnalytics(writer).get_overall_summary(),
    )
    for number, builder in enumerate((_pairs, _scores)):
        _folder, spec = builder(tmp_path / f"s{number}")
        if builder is _pairs:
            _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_A})
        else:
            apply_answers(spec, _score_answers(spec, "5", "1"))
        so.record_outcome(spec, path)
    learn_spec, _ = _learning_sitting(tmp_path / "s9", {"a": 5, "b": 1, "c": 5, "d": 1})
    so.record_outcome(learn_spec, path)
    assert len(so.read_outcomes(path)) == 3

    writer = LearningRecordWriter(path)
    after = (
        writer.get_ratings_for_experiment("image-exp"),
        writer.get_rating_details_for_experiment("image-exp"),
        LearningAnalytics(writer).get_overall_summary(),
    )
    after_engine = RecommendationEngine(path).recommend("portrait", "txt2img")

    assert before_engine.recommendations
    assert after == before
    assert after_engine.to_ui_format() == before_engine.to_ui_format()
    assert LearningAnalytics(writer).get_overall_summary().total_ratings == 6
    assert writer.get_ratings_for_experiment("exp-learn") == {}


# -- the digest ----------------------------------------------------------------------------------------------------


def test_the_digest_lists_outcomes_as_findings_and_proposes_nothing(tmp_path: Path) -> None:
    records = tmp_path / "learning_records.jsonl"
    _folder, video = _pairs(tmp_path / "v")
    _answer_pairs(video, {"p01": ALL_A, "p02": ALL_A})
    so.record_outcome(video, records, supports="workflow:wan_a14b@1.0.0")
    image, _ = _learning_sitting(tmp_path / "i", {"a": 4, "b": 2, "c": 5, "d": 3})
    so.record_outcome(image, records)

    digest = ld.load_digest(records, lambda _ids: {})

    assert digest.problems == () and digest.proposals == ()
    by_class = {f.evidence_class: f for f in digest.findings}
    assert set(by_class) == {ld.CLASS_VIDEO, ld.CLASS_BLIND_SITTING}
    assert "arm_one ahead" in by_class[ld.CLASS_VIDEO].statement
    assert "Backs workflow:wan_a14b@1.0.0" in by_class[ld.CLASS_VIDEO].statement
    assert by_class[ld.CLASS_BLIND_SITTING].limitation == ld.SITTING_LIMITATION
    assert by_class[ld.CLASS_VIDEO].fingerprint == by_class[ld.CLASS_VIDEO].fingerprint
    # Deriving it again changes nothing and adds nothing to the file.
    before = records.read_bytes()
    assert ld.load_digest(records, lambda _ids: {}) == digest
    assert records.read_bytes() == before


def test_a_digest_with_no_outcomes_is_unchanged(tmp_path: Path) -> None:
    digest = ld.load_digest(tmp_path / "learning_records.jsonl", lambda _ids: {})

    assert digest == ld.Digest()


def test_the_reader_skips_damaged_lines(tmp_path: Path) -> None:
    records = tmp_path / "learning_records.jsonl"
    records.write_text(
        f'not json {SITTING_OUTCOME_KIND}\n{{"metadata": {{"record_kind": "{SITTING_OUTCOME_KIND}"}}}}\n',
        encoding="utf-8",
    )

    assert so.read_outcomes(records) == ()


# -- the command ---------------------------------------------------------------------------------------------------


def test_the_command_records_refuses_and_stays_idempotent(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, spec = _pairs(tmp_path)
    records = tmp_path / "records.jsonl"
    args = ["--folder", str(folder), "record-outcome", "pairs-1", "--records", str(records)]

    assert main(args) == 1  # not rated yet
    captured = capsys.readouterr()
    assert "not recorded: not rated yet" in captured.err and not records.exists()

    _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_A})
    assert main([*args, "--dry-run"]) == 0
    assert "would record" in capsys.readouterr().out and not records.exists()
    assert outcome_of(folder, "pairs-1") == ""
    assert main(args) == 0
    assert "recorded:" in capsys.readouterr().out
    assert outcome_of(folder, "pairs-1")  # the History says what came of it
    write_outcome(folder, "pairs-1", "Written by hand.")
    assert main(args) == 0
    assert "already recorded" in capsys.readouterr().out
    assert outcome_of(folder, "pairs-1") == "Written by hand."
    assert len(_lines(records)) == 1


def test_the_command_refuses_unknown_tasks_and_a_shared_supports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, _spec_ = _pairs(tmp_path)
    records = tmp_path / "records.jsonl"
    base = ["--folder", str(folder), "record-outcome", "--records", str(records)]

    assert main([*base, "no-such-task"]) == 1
    assert "no registered task" in capsys.readouterr().err
    assert main([*base, "pairs-1", "other-1", "--supports", "profile:x@1"]) == 1
    assert "exactly one" in capsys.readouterr().err
    assert main([*base, "pairs-1", "--supports", "bad ref"]) == 1
    assert not records.exists()


def test_one_unrated_sitting_does_not_stop_the_others(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, spec = _pairs(tmp_path)
    _answer_pairs(spec, {"p01": ALL_A, "p02": ALL_B})
    records = tmp_path / "records.jsonl"

    code = main(
        [
            "--folder",
            str(folder),
            "record-outcome",
            "missing-1",
            "pairs-1",
            "--records",
            str(records),
        ]
    )

    assert code == 1
    assert "pairs-1: recorded" in capsys.readouterr().out
    assert len(_lines(records)) == 1


def test_a_learning_sitting_records_beside_the_ratings_it_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    spec, records = _learning_sitting(tmp_path, {"a": 4, "b": 2, "c": 5, "d": 3})
    folder = tmp_path / "registry"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "learn-1.json").write_text(json.dumps(dict(spec.data)), encoding="utf-8")
    before = len(_lines(records))

    assert main(["--folder", str(folder), "record-outcome", "learn-1"]) == 0

    rows = _lines(records)
    assert len(rows) == before + 1
    assert rows[-1]["metadata"]["record_kind"] == SITTING_OUTCOME_KIND


def test_the_outcome_code_reaches_no_queue_runner_gateway_or_backend() -> None:
    tree = ast.parse(Path(so.__file__).read_text(encoding="utf-8"))
    imported = {
        name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for name in [node.module or "", *(alias.name for alias in node.names)]
    }
    for banned in (
        "src.queue",
        "src.controller",
        "src.pipeline",
        "src.gui",
        "JobService",
        "gateway",
        "src.api",
    ):
        assert not any(banned in name for name in imported), banned
