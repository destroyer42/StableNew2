"""LEARN-PAIR P1b: a new clip records its picture, a finished clip appends one link row, older clips are backfilled once.

Temporary SQLite (a real ``JobRepository`` and ``JobService`` with a FIFO driver in place of the runner), real picture
and clip files under ``tmp_path``, and the real Video Workflow builder. No backend, model, GPU or network.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from src.learning import clip_pair_links as links
from src.learning.clip_pair_links import (
    REFUSED_CLIP_CHANGED,
    REFUSED_PICTURE_CHANGED,
    SKIP_CLIP_MISSING,
    SKIP_NO_OUTPUT,
    ClipPairLink,
    apply_backfill,
    attach_clip_pair_recorder,
    plan_backfill,
    read_links,
    record_finished_clip,
)
from src.learning.clip_pair_sources import RepositorySources, sha256_of_file
from src.learning.learning_analytics import LearningAnalytics
from src.learning.learning_record import CLIP_PAIR_LINK_KIND, LearningRecordWriter
from src.learning.recommendation_engine import RecommendationEngine
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.njr_core_v26 import StagePromptInfo
from src.utils.image_metadata import build_contract_kv, write_image_metadata
from tests.golden.test_njr_golden_reprocess_video import video_controller, video_form
from tests.helpers.batch_ops_201 import admit, make_stack, settle_fifo
from tests.helpers.njr_factory import make_pipeline_njr

ASSETS = Path(__file__).resolve().parents[1] / "golden" / "assets"
PROMPT = "closeup of one woman, zebrafish quillbeard, indoors"
SECRET_WORDS = ("zebrafish", "quillbeard")
#: The keys image Learning readers use; a link row carries none of them (invariant 8a).
IMAGE_RATING_KEYS = ("user_rating", "image_path", "artifact_sha256", "source_job_id")


def picture(tmp_path: Path, job_id: str = "pic-1", name: str = "pics/picture.png") -> Path:
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ASSETS / "portrait_480x832.png", path)
    if job_id:
        payload = {"job_id": job_id, "stage": "txt2img", "generation": {"model": "m"}}
        assert write_image_metadata(
            path, build_contract_kv(payload, job_id=job_id, run_id="run", stage="txt2img")
        )
    return path


def picture_job(job_id: str = "pic-1") -> NormalizedJobRecord:
    return make_pipeline_njr(
        job_id=job_id,
        positive_prompt=PROMPT,
        width=480,
        height=832,
        txt2img_prompt_info=StagePromptInfo(PROMPT, PROMPT, "", "", False),
    )


def built_clip(tmp_path: Path, source: Path) -> NormalizedJobRecord:
    controller, service = video_controller(tmp_path)
    controller.submit_video_workflow_job(source_image_path=source, form_data=video_form())
    (njr,) = service.submitted
    return njr


def clip_file(tmp_path: Path, name: str = "clip.mp4", data: bytes = b"clip bytes") -> Path:
    path = tmp_path / "output" / "video" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def clip_result(path: Path) -> dict[str, Any]:
    return {
        "success": True,
        "artifact": {
            "stage": "video_workflow",
            "artifact_type": "video",
            "primary_path": str(path),
            "output_paths": [str(path)],
        },
        "variants": [],
        "metadata": {},
    }


def link_rows(records: Path) -> list[dict[str, Any]]:
    if not records.is_file():
        return []
    rows = [json.loads(line) for line in records.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if row["metadata"].get("record_kind") == CLIP_PAIR_LINK_KIND]


def run_clip(tmp_path: Path, *, recorder: bool, records: Path) -> tuple[Any, Path, Path]:
    """A picture job and one clip made from its picture, both settled as completed (FIFO)."""

    stack = make_stack(tmp_path)
    if recorder:
        attach_clip_pair_recorder(stack.service, records_path=lambda: records)
    source = picture(tmp_path)
    clip = clip_file(tmp_path)
    njr = built_clip(tmp_path, source)
    admit(stack, [picture_job(), njr])
    settle_fifo(stack, results={1: clip_result(clip)})
    return stack, source, clip


# -- forward provenance (builder) ----------------------------------------------------------------------------------


def test_a_new_single_clip_carries_its_pictures_identity_and_invents_no_lineage(tmp_path):
    source = picture(tmp_path)
    njr = built_clip(tmp_path, source)

    identity = njr.extra_metadata["video_workflow"]["source_identity"]
    assert identity["original_sha256"] == sha256_of_file(source)
    assert identity["original_path"] == str(source)
    assert identity["prepared_sha256"] == sha256_of_file(Path(identity["prepared_path"]))
    assert identity["picture_job_id"] == "pic-1"
    # The embedded id is the file's own claim: no trusted lineage, no parent, no batch.
    assert "source_job_id" not in identity and "source_artifact_id" not in identity
    assert "parent_job_id" not in njr.extra_metadata and njr.source.parent_job_id is None
    assert "batch" not in njr.extra_metadata


def test_a_picture_without_a_stablenew_record_records_its_bytes_only(tmp_path):
    njr = built_clip(tmp_path, picture(tmp_path, job_id=""))

    identity = njr.extra_metadata["video_workflow"]["source_identity"]
    assert identity["original_sha256"] and "picture_job_id" not in identity


def test_an_unreadable_picture_record_never_refuses_the_clip(tmp_path, monkeypatch):
    import src.utils.image_metadata as metadata

    def broken(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        raise OSError("unreadable")

    monkeypatch.setattr(metadata, "read_image_metadata", broken)
    njr = built_clip(tmp_path, picture(tmp_path))
    assert "picture_job_id" not in njr.extra_metadata["video_workflow"]["source_identity"]


def test_the_join_uses_the_recorded_picture_job_even_after_the_picture_moved():
    from src.learning.clip_pairs import join_clip
    from tests.learning.test_clip_pairs_p1a import Sources, clip_job
    from tests.learning.test_clip_pairs_p1a import picture_job as stored_picture_job

    sha = "f" * 64
    snapshot = clip_job(identity={"original_sha256": sha, "picture_job_id": "pic-9"})
    pair = join_clip(
        "clip-1", snapshot, Sources(jobs={"pic-9": stored_picture_job("pic-9", PROMPT)})
    )
    assert (pair.method, pair.verified, pair.picture_job_id, pair.picture_sha256) == (
        "hash",
        True,
        "pic-9",
        sha,
    )
    # Without a recorded hash the file's claim is not trusted on its own: the path is read, as before.
    unhashed = clip_job(identity={"picture_job_id": "pic-9"})
    assert join_clip("clip-1", unhashed, Sources()).reason == "picture_missing"


# -- the link row and the completion handler -----------------------------------------------------------------------


def test_a_finished_clip_appends_one_link_row_with_ids_and_digests_only(tmp_path):
    records = tmp_path / "records.jsonl"
    stack, source, clip = run_clip(tmp_path, recorder=True, records=records)

    (row,) = link_rows(records)
    link = row["metadata"]["clip_pair"]
    clip_job = stack.repository.get_job_model(link["clip_job_id"])
    assert clip_job is not None and clip_job.status.value == "completed"
    assert link == {
        "v": 1,
        "clip_job_id": clip_job.job_id,
        "clip_sha256": sha256_of_file(clip),
        "picture_sha256": sha256_of_file(source),
        "picture_job_id": "pic-1",
        "ancestor_job_id": "pic-1",
        "verified": True,
        "method": "hash",
        "origin": "txt2img",
        "recorded_by": "completion",
    }
    # No prompt text anywhere in the row, and none of the image rating keys.
    text = records.read_text(encoding="utf-8").lower()
    assert not any(word in text for word in SECRET_WORDS)
    assert set(row["metadata"]) == {"record_kind", "clip_pair"}
    assert not any(key in row["metadata"] or key in link for key in IMAGE_RATING_KEYS)
    assert row["primary_model"] == "" and row["primary_steps"] == 0
    # Not a rating: analytics skip it.
    assert LearningAnalytics(LearningRecordWriter(records))._read_all_records() == []


def test_a_second_notice_of_the_same_clip_adds_nothing(tmp_path):
    records = tmp_path / "records.jsonl"
    stack, _source, _clip = run_clip(tmp_path, recorder=True, records=records)
    clip_job = stack.repository.get_job_model(
        link_rows(records)[0]["metadata"]["clip_pair"]["clip_job_id"]
    )

    def factory() -> RepositorySources:
        return RepositorySources(stack.path, app_root=tmp_path)

    assert record_finished_clip(records, clip_job, None, factory) == 0
    assert len(link_rows(records)) == 1


def test_a_job_that_is_not_a_clip_or_did_not_complete_records_nothing(tmp_path):
    records = tmp_path / "records.jsonl"
    stack = make_stack(tmp_path)
    attach_clip_pair_recorder(stack.service, records_path=lambda: records)
    source = picture(tmp_path)
    njr = built_clip(tmp_path, source)
    admit(stack, [picture_job(), njr])
    settle_fifo(stack, {1: "failed"}, results={1: clip_result(clip_file(tmp_path))})
    assert link_rows(records) == []


def test_a_clip_whose_picture_cannot_be_joined_gets_no_row(tmp_path):
    records = tmp_path / "records.jsonl"
    stack = make_stack(tmp_path)
    attach_clip_pair_recorder(stack.service, records_path=lambda: records)
    njr = built_clip(tmp_path, picture(tmp_path, job_id=""))  # no record, no decision: unjoined
    admit(stack, [njr])
    settle_fifo(stack, result=clip_result(clip_file(tmp_path)))
    assert link_rows(records) == []


def test_recommendations_do_not_change_with_link_rows_present(tmp_path):
    records = tmp_path / "learning_records.jsonl"
    rows = [
        {
            "timestamp": f"2026-03-10T21:0{index}:00",
            "primary_sampler": "Euler a",
            "primary_scheduler": "normal",
            "primary_steps": 20 + index,
            "primary_cfg_scale": 7.0,
            "base_config": {"prompt": "portrait", "stage": "txt2img"},
            "metadata": {"record_kind": kind, "user_rating": rating},
        }
        for index, (kind, rating) in enumerate(
            [("learning_experiment_rating", 4), ("review_tab_feedback", 5)]
        )
    ]
    records.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def output() -> tuple[Any, ...]:
        engine = RecommendationEngine(records)
        result = engine.recommend("portrait", "txt2img")
        return (
            engine._score_records(engine._load_records()),
            [(item.parameter_name, item.recommended_value) for item in result.recommendations],
            result.evidence_tier,
            result.automation_eligible,
        )

    before = output()
    assert before[1]
    written = links.append_links(
        records,
        [
            ClipPairLink("clip-1", "c" * 64, "a" * 64, "pic-1", "pic-1", True, "hash", "txt2img"),
            ClipPairLink("clip-2", "d" * 64, "b" * 64, "pic-2", "pic-0", False, "path", "img2img"),
        ],
        recorded_by="backfill",
    )
    assert written == 2 and len(read_links(records)) == 2
    assert output() == before


def test_damaged_link_rows_are_ignored_and_do_not_block_a_real_one(tmp_path):
    records = tmp_path / "records.jsonl"
    damaged = [
        "not json",
        json.dumps({"metadata": {"record_kind": CLIP_PAIR_LINK_KIND, "clip_pair": {"v": 99}}}),
        json.dumps(
            {
                "metadata": {
                    "record_kind": CLIP_PAIR_LINK_KIND,
                    "clip_pair": {"v": 1, "clip_job_id": "x"},
                }
            }
        ),
    ]
    records.write_text("\n".join(damaged) + "\n", encoding="utf-8")
    assert read_links(records) == {}
    link = ClipPairLink("x", "e" * 64, "", "p", "p", True, "hash", "txt2img")
    assert links.append_links(records, [link, link], recorded_by="backfill") == 1
    assert list(read_links(records)) == [("x", "e" * 64)]


# -- the backfill --------------------------------------------------------------------------------------------------


def _plan(stack: Any, records: Path, tmp_path: Path) -> tuple[RepositorySources, Any]:
    sources = RepositorySources(stack.path, app_root=tmp_path)
    return sources, plan_backfill(sources, read_links(records))


def test_a_clip_that_finished_as_the_app_closed_is_caught_by_the_backfill_once(tmp_path):
    records = tmp_path / "records.jsonl"
    stack, source, clip = run_clip(tmp_path, recorder=False, records=records)  # no handler ran
    assert link_rows(records) == []

    sources, plan = _plan(stack, records, tmp_path)
    with sources:
        assert plan.clips == 1 and plan.already == 0 and len(plan.links) == 1
        assert not records.exists()  # planning writes nothing
        result = apply_backfill(records, plan, sources)
    assert result.appended == 1 and result.refused == {}
    (row,) = link_rows(records)
    assert row["metadata"]["clip_pair"]["recorded_by"] == "backfill"
    assert row["metadata"]["clip_pair"]["picture_sha256"] == sha256_of_file(source)
    assert row["metadata"]["clip_pair"]["clip_sha256"] == sha256_of_file(clip)

    sources, again = _plan(stack, records, tmp_path)
    with sources:
        assert again.links == () and again.already == 1
        assert apply_backfill(records, again, sources).appended == 0
    assert len(link_rows(records)) == 1


def test_the_backfill_adds_nothing_for_a_clip_the_handler_already_recorded(tmp_path):
    records = tmp_path / "records.jsonl"
    stack, _source, _clip = run_clip(tmp_path, recorder=True, records=records)
    sources, plan = _plan(stack, records, tmp_path)
    with sources:
        assert plan.links == () and plan.already == 1
    assert len(link_rows(records)) == 1


def test_apply_refuses_a_picture_or_clip_whose_bytes_changed_since_the_report(tmp_path):
    records = tmp_path / "records.jsonl"
    stack, source, clip = run_clip(tmp_path, recorder=False, records=records)

    # The picture changed between the report and the write (a later edit or a re-save).
    sources, plan = _plan(stack, records, tmp_path)
    with sources:
        assert plan.links and plan.links[0].picture_path
        source.write_bytes(source.read_bytes() + b"x")
        result = apply_backfill(records, plan, sources)
    assert result.appended == 0 and result.refused == {REFUSED_PICTURE_CHANGED: 1}
    assert link_rows(records) == []


def test_apply_refuses_a_clip_whose_bytes_changed_since_the_report(tmp_path):
    records = tmp_path / "records.jsonl"
    stack, _source, clip = run_clip(tmp_path, recorder=False, records=records)
    sources, plan = _plan(stack, records, tmp_path)
    with sources:
        clip.write_bytes(b"other clip bytes")
        result = apply_backfill(records, plan, sources)
    assert result.appended == 0 and result.refused == {REFUSED_CLIP_CHANGED: 1}
    assert link_rows(records) == []


def test_a_picture_changed_before_the_report_is_left_unjoined_not_linked(tmp_path):
    records = tmp_path / "records.jsonl"
    stack = make_stack(tmp_path)
    source = picture(tmp_path, job_id="")  # no embedded id: the proof rests on the file's bytes
    njr = built_clip(tmp_path, source)
    admit(stack, [njr])
    settle_fifo(stack, result=clip_result(clip_file(tmp_path)))
    source.write_bytes(source.read_bytes() + b"x")

    sources, plan = _plan(stack, records, tmp_path)
    with sources:
        assert plan.links == () and plan.skipped == {"picture_changed": 1}


def test_a_clip_with_no_output_or_a_missing_clip_file_is_counted_not_linked(tmp_path):
    records = tmp_path / "records.jsonl"
    stack = make_stack(tmp_path)
    source = picture(tmp_path)
    gone = clip_file(tmp_path, "gone.mp4")
    first = built_clip(tmp_path, source)
    second = built_clip(tmp_path / "second", source)
    admit(stack, [picture_job(), first, second])
    settle_fifo(stack, results={2: clip_result(gone)})
    gone.unlink()

    sources, plan = _plan(stack, records, tmp_path)
    with sources:
        assert plan.links == ()
        assert plan.skipped == {SKIP_NO_OUTPUT: 1, SKIP_CLIP_MISSING: 1}


@pytest.mark.parametrize("apply", [False, True])
def test_the_tool_reports_by_default_and_appends_only_with_apply(tmp_path, apply):
    from tools import backfill_clip_pair_links as tool

    records = tmp_path / "data" / "learning" / "learning_records.jsonl"
    records.parent.mkdir(parents=True)
    records.write_text("", encoding="utf-8")
    stack, _source, _clip = run_clip(tmp_path, recorder=False, records=records)
    stack.repository.close()
    database_before = stack.path.read_bytes()

    argv = ["--app-root", str(tmp_path), "--repository", str(stack.path)]
    assert tool.main([*argv, *(["--apply"] if apply else [])]) == 0
    assert stack.path.read_bytes() == database_before  # the repository is only read
    assert len(link_rows(records)) == (1 if apply else 0)
    assert tool.main([*argv, "--apply"]) == 0
    assert tool.main([*argv, "--apply"]) == 0
    assert len(link_rows(records)) == 1  # a second run adds nothing
