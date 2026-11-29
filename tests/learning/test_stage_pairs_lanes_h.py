"""REVIEW-LANES LANES-H: how a stage pair counts in Learning (design section 7), one test per reader.

A job's versions of one picture decided together are one unit: kept when any is kept, deleted only by Neither. A
version set aside for another (``superseded``) is never a dislike. "Which version you kept" counts the picks.
"""

from __future__ import annotations

import json

from src.app.site_native_review import _view
from src.learning.decision_rates import build_report, current_decisions
from src.learning.recommendation_engine import RecommendationEngine
from src.learning.stage_picks import (
    NO_PROFILE,
    adetailer_profile,
    build_stage_pick_report,
    read_stage_picks,
    stage_picks,
    summary_lines,
)

PATH = "txt2img+adetailer"


def row(
    digest: str,
    disposition: str,
    *,
    group: str = "",
    role: str = "",
    order: int = 0,
    job: str = "job-1",
    stage: str = "",
    favorite: bool = False,
) -> dict:
    metadata: dict = {
        "record_kind": "review_disposition",
        "artifact_sha256": digest * 64 if len(digest) == 1 else digest,
        "review_disposition": disposition,
        "source_job_id": job,
    }
    if stage:
        metadata["stage"] = stage
    if favorite:
        metadata["review_favorite"] = True
    if group:
        metadata["review_pair"] = {"group": group, "role": role, "stage_path": PATH}
        if order:
            stage_of = {1: "txt2img", 2: "adetailer"}[order]
            metadata["review_pair"].update(order=order, of=2, stage=stage_of)
    return {"metadata": metadata, "primary_sampler": "Euler a", "primary_steps": 30}


def keep_final(group: str, job: str = "job-1") -> list[dict]:
    return [
        row(f"{group}-final", "retain", group=group, role="chosen", order=2, job=job),
        row(f"{group}-t2i", "discard", group=group, role="superseded", order=1, job=job),
    ]


def keep_earlier(group: str, job: str = "job-1") -> list[dict]:
    return [
        row(f"{group}-t2i", "retain", group=group, role="chosen", order=1, job=job),
        row(f"{group}-final", "discard", group=group, role="superseded", order=2, job=job),
    ]


def keep_both(group: str) -> list[dict]:
    return [
        row(f"{group}-t2i", "retain", group=group, role="both", order=1),
        row(f"{group}-final", "retain", group=group, role="both", order=2),
    ]


def neither(group: str) -> list[dict]:
    return [
        row(f"{group}-t2i", "discard", group=group, role="neither", order=1),
        row(f"{group}-final", "discard", group=group, role="neither", order=2),
    ]


# -- LEARN-JOIN keep rates (decision_rates) ---------------------------------------------------------------------------


def test_each_group_decision_is_one_unit_and_a_set_aside_version_is_never_a_delete():
    decisions = current_decisions(
        [*keep_final("a"), *keep_earlier("b"), *keep_both("c"), *neither("d")]
    )

    by_digest = {decision.digest: decision for decision in decisions}
    assert len(decisions) == 4  # four jobs, not eight pictures
    assert by_digest["a-final"].disposition == "retain"
    assert by_digest["b-t2i"].disposition == "retain"  # Keep this: the earlier version
    assert by_digest["c-final"].disposition == "retain"  # Keep both: one keep
    assert by_digest["d-final"].disposition == "discard"  # Neither: the only delete
    assert sorted(by_digest["a-final"].members) == ["a-t2i"]

    report = build_report(
        decisions, {}, published={f"{g}-{m}" for g in "abcd" for m in ("t2i", "final")}
    )
    assert (report.overall.kept, report.overall.deleted) == (3, 1)
    assert report.undecided == 0  # every member, set-aside ones included, is decided


def test_a_later_single_decision_takes_a_member_out_of_its_group():
    rows = [
        *keep_both("e"),
        row("e-final", "discard"),
    ]  # the owner later deleted the final on the desktop

    decisions = {decision.digest: decision.disposition for decision in current_decisions(rows)}

    assert decisions == {"e-t2i": "retain", "e-final": "discard"}


def test_rows_from_before_stage_pairs_are_left_as_they_are():
    rows = [row("f-t2i", "retain", stage="txt2img"), row("f-final", "discard", stage="adetailer")]

    assert sorted(d.disposition for d in current_decisions(rows)) == ["discard", "retain"]


# -- recommendation engine soft scores ------------------------------------------------------------------------------


def test_the_soft_scores_skip_a_set_aside_version():
    final, earlier = keep_final("g")

    assert RecommendationEngine._disposition_is_evidence(final)
    assert not RecommendationEngine._disposition_is_evidence(earlier)
    assert RecommendationEngine._disposition_is_evidence(
        neither("h")[0]
    )  # Neither is a real delete


# -- Operator site native review ------------------------------------------------------------------------------------


def test_native_review_shows_a_set_aside_version_as_undecided():
    _final, earlier = keep_final("i")

    assert _view("decision", earlier) == {"decision": ""}
    assert _view("decision", neither("j")[0]) == {"decision": "discard"}


# -- "which version you kept" ---------------------------------------------------------------------------------------


def test_which_version_you_kept_counts_jobs_by_outcome_and_old_rows_once():
    rows = [
        *keep_final("k"),
        *keep_earlier("l"),
        *keep_both("m"),
        *neither("n"),
        # before stage pairs: both images decided on their own, counted once by the final
        row("o-t2i", "retain", job="job-old", stage="txt2img"),
        row("o-final", "discard", job="job-old", stage="adetailer"),
    ]

    picks, separate, final_kept = stage_picks(rows)
    report = build_stage_pick_report(picks, separate_jobs=separate, separate_final_kept=final_kept)

    counts = report.overall
    assert (counts.final, counts.earlier, counts.both, counts.neither) == (1, 1, 1, 1)
    assert counts.picks == 2 and counts.jobs == 4
    assert (report.separate_jobs, report.separate_final_kept) == (1, 0)
    assert [row.option for row in report.by_stage_path] == [PATH]
    assert report.by_stage_path[0].difference == "not enough yet"
    assert any("one image at a time" in line for line in summary_lines(report))


def test_which_version_you_kept_compares_adetailer_profiles_past_the_floor(tmp_path):
    rows = []
    for index in range(40):  # the "strong" profile: the earlier version kept 30 times in 40
        job = f"strong-{index}"
        rows += (keep_earlier if index < 30 else keep_final)(f"s{index:02d}", job=job)
    for index in range(40):  # "light": kept the final 36 times in 40
        job = f"light-{index}"
        rows += (keep_earlier if index < 4 else keep_final)(f"l{index:02d}", job=job)
    records = tmp_path / "learning_records.jsonl"
    records.write_text("".join(json.dumps(found) + "\n" for found in rows), encoding="utf-8")

    def snapshots(job_ids):
        mode = {"strong": "face_strong", "light": "face_light"}
        return {
            job: {"workload": {"config": {"adetailer": {"face_mode": mode[job.split("-")[0]]}}}}
            for job in job_ids
        }

    report = read_stage_picks(records, snapshots)

    rows_by = {found.option: found for found in report.by_adetailer_profile}
    assert rows_by["face_strong"].counts.earlier == 30 and rows_by["face_light"].counts.earlier == 4
    assert rows_by["face_strong"].difference.startswith("earlier kept +")
    assert rows_by["face_light"].difference.startswith("earlier kept -")


def test_the_adetailer_profile_comes_from_the_snapshot():
    assert adetailer_profile({}) == NO_PROFILE
    snapshot = {
        "normalized_job": {
            "workload": {"config": {"adetailer": {"adetailer_model": "face_yolov8n.pt"}}}
        }
    }
    assert adetailer_profile(snapshot) == "face_yolov8n.pt"


def test_a_stage_unit_keeps_its_members_reasons_and_the_kept_members_lane():
    final, earlier = keep_final("p")
    final["metadata"]["review_reasons"] = ["great_face"]
    final["metadata"]["review_lane"] = {"id": "gallery", "album": None}
    both = keep_both("q")
    both[0]["metadata"]["review_reasons"] = ["great_light"]
    both[1]["metadata"]["review_reasons"] = ["great_face"]

    units = {d.digest: d for d in current_decisions([final, earlier, *both])}

    assert units["p-final"].reasons == ("great_face",) and units["p-final"].lane == "gallery"
    assert units["q-final"].reasons == ("great_light", "great_face")
