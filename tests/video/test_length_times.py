"""CLIP-LENGTH-COST: the expected time of each clip length, from finished clips."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest

from src.queue.job_history_store import JobHistoryEntry
from src.queue.job_model import JobStatus
from src.services import duration_stats_service
from src.services.duration_stats_service import DurationStatsService
from src.video.length_times import expected_seconds, length_times_line, time_words


def test_a_length_with_its_own_runs_is_their_median() -> None:
    samples = [(81, 200.0), (81, 240.0), (81, 900.0)]

    assert expected_seconds(samples, [81]) == {81: 240.0}


def test_a_length_without_history_is_scaled_by_frames() -> None:
    samples = [(81, 162.0), (81, 162.0), (81, 162.0), (33, 66.0)]  # 2 s a frame

    assert expected_seconds(samples, [33, 121]) == {33: 66.0, 121: 242.0}


@pytest.mark.parametrize("samples", [[], [(81, 100.0), (81, 100.0)], [(0, 1.0), (81, 0.0)] * 3])
def test_too_little_history_gives_no_number(samples) -> None:
    assert expected_seconds(samples, [81]) == {81: None}


@pytest.mark.parametrize(
    ("seconds", "words"),
    [
        (None, "no data yet"),
        (20.0, "under 1 min"),
        (50.0, "about 1 min"),
        (229.0, "about 4 min"),
        (3590.0, "about 1 h"),
        (4300.0, "about 1 h 10 min"),
    ],
)
def test_the_words_are_coarse(seconds, words) -> None:
    assert time_words(seconds) == words


def _clip(job_id, frames, seconds, *, size=(832, 480), status=JobStatus.COMPLETED):
    record = SimpleNamespace(frames=frames, size=size)
    return JobHistoryEntry(
        job_id=job_id,
        created_at=datetime.utcnow(),
        status=status,
        duration_ms=int(seconds * 1000),
        snapshot={"record": record},
    )


def _stats(monkeypatch, *entries) -> DurationStatsService:
    """A refreshed service whose snapshots are stand-in video records."""

    def record(snapshot):
        found = snapshot["record"]
        width, height = found.size
        return SimpleNamespace(
            workload_kind=SimpleNamespace(value="video"),
            stage_chain_labels=("video_workflow",),
            config={
                "video_workflow": {
                    "workflow_id": "engine",
                    "workflow_version": "1",
                    "frame_count": found.frames,
                    "width": width,
                    "height": height,
                }
            },
        )

    monkeypatch.setattr(duration_stats_service, "normalized_job_from_snapshot", record)
    service = DurationStatsService(SimpleNamespace(list_jobs=lambda limit: list(entries)))
    service.refresh()
    return service


def test_the_history_keeps_to_completed_clips_of_the_engine_and_size(monkeypatch) -> None:
    stats = _stats(
        monkeypatch,
        *[_clip(f"a{n}", 81, 100) for n in range(3)],
        *[_clip(f"b{n}", 81, 500, size=(480, 832)) for n in range(3)],
        _clip("failed", 81, 5, status=JobStatus.FAILED),
    )

    assert stats.clip_samples("engine", "1", (832, 480)) == ([(81, 100.0)] * 3, False)
    samples, other_sizes = stats.clip_samples("engine", "1", (640, 640))
    assert (len(samples), other_sizes) == (6, True)
    assert stats.clip_samples("engine", "2") == ([], False)


def test_the_form_line_names_each_length(monkeypatch) -> None:
    stats = _stats(monkeypatch, *[_clip(f"a{n}", 81, 240) for n in range(3)])
    options = [SimpleNamespace(label="2.1 s", frames=33), SimpleNamespace(label="5.1 s", frames=81)]

    line = length_times_line(stats, ("engine", "1"), None, options)

    assert line == "Time on this PC: 2.1 s: about 2 min · 5.1 s: about 4 min"
    assert length_times_line(stats, ("other", "1"), None, options) == (
        "Time on this PC: no data yet"
    )
