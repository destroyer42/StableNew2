"""QUEUE-JOB-DETAILS: what a queued job says about itself, and its estimate from past runs (no Tk, no app)."""

from __future__ import annotations

from types import SimpleNamespace

from src.gui.view_contracts.job_summary_contract import (
    JobEstimate,
    describe_job,
    estimate_job,
    estimate_queue,
    format_estimate,
    format_queue_total,
    format_running_eta,
)
from src.pipeline.job_facts import job_facts
from src.pipeline.job_models_v2 import UnifiedJobSummary
from src.services.duration_stats_service import DurationStatsService
from tests.helpers.njr_factory import make_pipeline_njr, make_stage_config

MODEL = "C:\\models\\juggernautXL.safetensors"


def _image(job_id: str = "img", model: str = MODEL, size: int = 1024, images: int = 4):
    return make_pipeline_njr(
        job_id=job_id,
        stage_chain=[make_stage_config("txt2img", steps=30, model=model)],
        width=size,
        height=size,
        images_per_prompt=images,
    )


def _video(job_id: str = "vid", frames: int = 121, fps: int = 24):
    return make_pipeline_njr(
        job_id=job_id,
        stage_chain=[make_stage_config("video_workflow")],
        base_model="",
        config={
            "video_workflow": {
                "workflow_id": "wan22",
                "frame_count": frames,
                "fps": fps,
                "video_execution": {"backend_id": "comfy"},
                "source_preparation": {"target_dimensions": {"width": 832, "height": 480}},
            }
        },
        extra_metadata={"video_workflow": {"display_name": "Wan2.2 TI2V"}},
    )


def _entry(record, seconds: float):
    return SimpleNamespace(
        job_id="job-1",
        duration_ms=int(seconds * 1000),
        snapshot={"normalized_job": record.to_dict()},
    )


def _stats(entries) -> DurationStatsService:
    store = SimpleNamespace(list_jobs=lambda limit=1000: entries)
    service = DurationStatsService(history_store=store)
    service.refresh()
    return service


def test_image_job_row_says_type_model_size_amount_and_steps() -> None:
    summary = UnifiedJobSummary.from_normalized_record(_image())

    assert (
        describe_job(summary)
        == "Image \u00b7 juggernautXL \u00b7 1024\u00d71024 \u00b7 4 img \u00b7 30 steps"
    )
    assert "unknown" not in describe_job(summary).lower()


def test_video_job_row_says_engine_backend_size_and_clip_length() -> None:
    summary = UnifiedJobSummary.from_normalized_record(_video())

    assert describe_job(summary) == (
        "Video \u00b7 Wan2.2 TI2V (comfy) \u00b7 832\u00d7480 \u00b7 5.0 s clip (121 fr @ 24 fps)"
    )
    assert (summary.width, summary.height) == (832, 480)


def test_job_with_missing_fields_leaves_them_out_and_never_prints_unknown_or_zero_size() -> None:
    bare = SimpleNamespace(
        stage_chain_labels=["txt2img"], base_model="unknown", width=0, height=0, steps=0
    )

    text = describe_job(bare)

    assert text == "Image \u00b7 1 img"
    assert "unknown" not in text and "0\u00d70" not in text
    fallback = UnifiedJobSummary.get_display_summary(
        UnifiedJobSummary.from_normalized_record(_video())
    )
    assert "\u00c3" not in fallback and "0\u00d70" not in fallback and "unknown" not in fallback


def test_the_multiplication_sign_is_the_real_character() -> None:
    summary = UnifiedJobSummary.from_normalized_record(_image())

    for text in (summary.get_display_summary(), describe_job(summary)):
        assert "\u00d7" in text and "\u00c3" not in text


def test_estimate_is_exact_for_the_same_job_rough_for_a_similar_one_and_unknown_without_history() -> (
    None
):
    # 4 images in 120 s: 30 s per image
    stats = _stats([_entry(_image(f"h{n}"), 120.0) for n in range(3)])

    def summary(job):
        return UnifiedJobSummary.from_normalized_record(job)

    same = estimate_job(stats, summary(_image()))
    other_size = estimate_job(stats, summary(_image("x", size=768, images=2)))
    other_model = estimate_job(stats, summary(_image("y", model="other")))

    assert same == JobEstimate(120.0, False)
    assert other_size == JobEstimate(
        60.0, True
    )  # same model, other size: per image, scaled to 2 images
    assert other_model == JobEstimate(120.0, True)  # same stages only
    assert format_estimate(same) == "about 2 min"
    assert format_estimate(other_size) == "about 1 min (rough)"
    assert estimate_job(stats, summary(_video())) == JobEstimate()
    assert format_estimate(JobEstimate()) == "time unknown"


def test_video_and_image_history_are_kept_apart() -> None:
    stats = _stats([_entry(_video(f"v{n}"), 600.0) for n in range(3)])

    assert estimate_job(stats, UnifiedJobSummary.from_normalized_record(_video())) == JobEstimate(
        600.0, False
    )
    assert estimate_job(stats, UnifiedJobSummary.from_normalized_record(_image())).seconds is None
    assert estimate_job(
        stats, UnifiedJobSummary.from_normalized_record(_video(frames=49))
    ) == JobEstimate(600.0, True)


def test_queue_total_sums_estimates_adds_the_running_remainder_and_is_rough_when_any_part_is() -> (
    None
):
    stats = _stats([_entry(_image(f"h{n}"), 120.0) for n in range(3)])
    image = UnifiedJobSummary.from_normalized_record(_image())
    video = UnifiedJobSummary.from_normalized_record(_video())

    exact = estimate_queue(stats, [image, image], running=image, elapsed=60.0)
    assert exact.seconds == 120.0 + 120.0 + 60.0 and not exact.rough
    assert format_queue_total(exact) == "Est. total: about 5 min"

    mixed = estimate_queue(stats, [image, video])
    assert mixed.seconds == 120.0 and mixed.rough and mixed.unknown_jobs == 1
    assert format_queue_total(mixed) == "Est. total: about 2 min (rough, 1 job without history)"

    nothing = estimate_queue(stats, [video])
    assert nothing.seconds is None
    assert format_queue_total(nothing) == "Est. total: time unknown"


def test_running_eta_is_the_estimate_less_the_elapsed_time() -> None:
    assert format_running_eta(JobEstimate(600.0, True), 120.0) == "ETA: about 8 min (rough)"
    assert format_running_eta(JobEstimate(600.0, False), 700.0) == "ETA: past the usual time"
    assert format_running_eta(JobEstimate(), 10.0) == "ETA: time unknown"


def test_facts_of_a_record_and_of_its_summary_agree() -> None:
    record = _video()

    assert job_facts(record) == UnifiedJobSummary.from_normalized_record(record).facts


def test_phone_queue_detail_carries_size_and_clip_length() -> None:
    from src.app.phone_control.sections_queue import describe

    label, detail = describe(_video())

    assert label == "Clip"
    assert "832\u00d7480" in detail and "5.0 s clip (121 fr @ 24 fps)" in detail


def test_the_queue_projection_carries_a_running_jobs_real_start() -> None:
    from datetime import datetime, timedelta
    from types import SimpleNamespace

    from src.controller.app_controller_services.queue_projection import QueueSummaryProjector
    from tests.helpers.job_helpers import make_test_njr

    started = datetime.utcnow() - timedelta(seconds=90)
    job = SimpleNamespace(
        job_id="j1",
        status="running",
        started_at=started,
        _normalized_record=make_test_njr(job_id="j1"),
    )
    waiting = SimpleNamespace(
        job_id="j2", status="queued", started_at=None, _normalized_record=make_test_njr(job_id="j2")
    )
    summaries = QueueSummaryProjector().project([job, waiting]).summaries
    by_id = {s.job_id: s for s in summaries}
    assert by_id["j1"].started_at == started
    assert by_id["j2"].started_at is None
