"""IG-7: a rated, completed batch with a capability hands its outcome over exactly once."""
# ruff: noqa: F811 (imported fixtures are used as arguments)

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.batch_inbox.outcome import BatchOutcomes, PacketSink, app_commit, overall_verdict
from src.app.batch_inbox.rating_sitting import VERDICT_CRITERION, BatchRatingSittings
from src.queue.job_model import JobStatus
from src.video.video_eval_rating_task import apply_answers, load_rating_specs
from tests.app.batch_inbox.test_rating_sitting import batch_of, clips  # noqa: F401
from tests.app.batch_inbox.test_service import (  # noqa: F401
    FakePlanner,
    jobs,
    service,
    store,
)

CAPABILITY = "VID-Q2.fun-control-5b-canny"
JOB_IDS = ("j1", "j2")


def entry(status: JobStatus = JobStatus.COMPLETED, vram: int = 9000) -> Any:
    peaks = {"peak_vram_mib": vram, "peak_ram_mib": 30000}
    return SimpleNamespace(status=status, result={"metadata": {"resource_peaks": peaks}})


class Rig:
    def __init__(self, tmp_path: Path, clips: dict[str, str], inbox: Any, **changes: Any) -> None:
        self.rating = tmp_path / "rating_tasks"
        self.entries = {"j1": entry(vram=9000), "j2": entry(vram=11000)}
        self.batch = batch_of(inbox, review={"kind": "rating", "sitting": "pairs"}, **changes)
        self.sitting = BatchRatingSittings(self.rating, lambda job_id: [clips[job_id]])(
            self.batch, JOB_IDS
        )
        self.outcomes = BatchOutcomes(
            tmp_path / "outcomes", lambda: self.rating, self.entries.get, commit="abc123"
        )

    def finish(self) -> bool:
        return self.outcomes.finished(self.batch, JOB_IDS, self.sitting)

    def rate(self, *verdicts: str) -> None:
        (spec,) = [s for _p, s, _e in load_rating_specs(self.rating) if s]
        apply_answers(
            spec,
            [
                {
                    "item_id": item,
                    "clip_id": clip,
                    "values": {"overall": "4", VERDICT_CRITERION: verdict},
                }
                for (item, clip), verdict in zip(spec.units(), verdicts, strict=True)
            ],
        )

    def packets(self) -> list[dict[str, Any]]:
        return [
            json.loads(path.read_bytes()) for path in self.outcomes.folder.glob("*.outcome.json")
        ]


@pytest.fixture
def rig(tmp_path: Path, clips: dict[str, str], inbox: Any) -> Rig:
    return Rig(tmp_path, clips, inbox, capability=CAPABILITY)


def test_a_capability_batch_is_scored_and_asks_a_verdict_per_output(rig: Rig) -> None:
    (spec,) = [s for _p, s, _e in load_rating_specs(rig.rating) if s]

    assert spec.kind == "scores" and len(spec.items) == 2
    assert [c["criterion_id"] for c in spec.criteria] == ["overall", VERDICT_CRITERION]


def test_a_rated_batch_hands_over_once(rig: Rig) -> None:
    assert rig.finish()
    assert rig.outcomes.collect() == [] and rig.packets() == []  # unrated: nothing

    rig.rate("PASS", "KEEP")

    assert rig.outcomes.collect() == [rig.batch.batch_id]
    (packet,) = rig.packets()
    assert packet["verdict"] == "KEEP" and packet["rated_by"] == "owner"
    assert packet["capability"] == CAPABILITY and packet["sitting_id"] == rig.sitting
    assert packet["job_ids"] == list(JOB_IDS)
    assert packet["peaks"] == {
        "peak_vram_mib": 11000.0,
        "peak_ram_mib": 30000.0,
        "app_commit": "abc123",
    }
    assert rig.outcomes.collect() == []
    assert rig.finish() is False  # finishing again keeps nothing
    sink = PacketSink(rig.outcomes.folder)
    again = sink.record(rig.batch.batch_id, JOB_IDS, {}, "s", "owner", "FAIL", "", CAPABILITY)
    assert again is False and rig.packets() == [packet]


def test_a_batch_with_a_failed_job_or_no_capability_leaves_nothing(
    tmp_path: Path, clips: dict[str, str], inbox: Any, rig: Rig
) -> None:
    rig.entries["j2"] = entry(JobStatus.FAILED)
    assert rig.finish() is False and not rig.outcomes.folder.exists()

    plain = Rig(tmp_path / "plain", clips, inbox)
    assert plain.finish() is False and not plain.outcomes.folder.exists()


@pytest.mark.parametrize(
    ("verdicts", "expected"),
    [(("PASS", "PASS"), "PASS"), (("PASS", "KEEP"), "KEEP"), (("KEEP", "FAIL"), "FAIL")],
)
def test_the_worst_verdict_is_the_batch_verdict(verdicts: tuple[str, ...], expected: str) -> None:
    assert overall_verdict(verdicts) == expected


def test_every_pass_of_the_service_collects_and_a_failure_there_is_contained(
    store: Any, jobs: Any, inbox: Any
) -> None:
    calls: list[int] = []

    def broken() -> None:
        calls.append(1)
        raise OSError("disk")

    assert service(store, jobs, inbox, FakePlanner(), on_pass=broken).tick().state == "idle"
    assert calls == [1]


def test_without_git_there_is_no_commit(tmp_path: Path) -> None:
    assert app_commit(tmp_path) == ""
