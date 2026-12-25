"""The nightly check with stand-ins: when it starts, what it leaves alone, and how a missing name is reported."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.app.nightly_check import jobs
from src.app.nightly_check.service import NightlyCheck
from src.queue.job_model import JobStatus

NIGHT = datetime(2030, 1, 10, 2, 0)


class Queue:
    """A job service whose jobs finish only when the test says so."""

    def __init__(self) -> None:
        self.paused = False
        self.waiting: list[Any] = []
        self.entries: dict[str, Any] = {}
        self.submitted: list[str] = []
        self.history_store = SimpleNamespace(
            get_setting=lambda key, default: self.paused, get_job=self.entries.get
        )
        self.queue = SimpleNamespace(
            is_dispatch_fenced=lambda: False,
            list_jobs=lambda status: self.waiting if status is JobStatus.QUEUED else [],
        )

    def submit_njrs(self, records: list[Any], policy: Any) -> None:
        self.submitted += [record.job_id for record in records]

    def finish_last(self, status: JobStatus = JobStatus.COMPLETED, error: str = "") -> None:
        self.entries[self.submitted[-1]] = SimpleNamespace(status=status, error_message=error)


class Night:
    def __init__(self, tmp_path: Path, *steps: jobs.Step) -> None:
        self.tmp_path = tmp_path
        self.queue = Queue()
        self.now = NIGHT
        self.version = "a"
        self.on = True
        self.steps = list(steps) or [step("one")]

    def check(self) -> NightlyCheck:
        """A fresh one, as after a restart: everything it knows is on disk."""

        return NightlyCheck(
            self.tmp_path / "state",
            self.tmp_path / "out",
            job_service=self.queue,
            steps=lambda: self.steps,
            outputs_of=lambda job_id: [],
            version=lambda: self.version,
            enabled=lambda: self.on,
            clock=lambda: self.now,
        )


def step(key: str, build: Any = None) -> jobs.Step:
    return jobs.Step(key, key.title(), build or (lambda job_id: SimpleNamespace(job_id=job_id)))


def test_it_starts_only_on_an_empty_queue_that_nobody_paused(tmp_path) -> None:
    night = Night(tmp_path)
    night.queue.paused = True
    night.check().tick()
    night.queue.paused = False
    night.queue.waiting = [object()]
    night.check().tick()
    assert "run" not in night.check().state()

    night.queue.waiting = []
    check = night.check()
    check.tick()
    check.tick()
    assert len(night.queue.submitted) == 1


def test_another_job_goes_first_and_the_rest_waits(tmp_path) -> None:
    night = Night(tmp_path, step("one"), step("two"))
    check = night.check()
    check.tick()
    check.tick()
    night.queue.finish_last()
    night.queue.waiting = [object()]  # a job from the phone
    check.tick()
    check.tick()
    assert len(night.queue.submitted) == 1

    night.queue.waiting = []
    check.tick()
    assert night.queue.submitted[-1].endswith("-two")


def test_it_stops_after_45_minutes(tmp_path) -> None:
    night = Night(tmp_path, step("one"), step("two"))
    check = night.check()
    check.tick()
    night.now += timedelta(minutes=45)
    check.tick()

    line, failed = check.line()
    assert line.startswith("Nightly check: 0 of 6 worked")
    assert failed == ["One: not run: time ran out", "Two: not run: time ran out"]
    assert night.queue.submitted == []


def test_one_run_a_night_and_one_a_version_also_after_a_restart(tmp_path) -> None:
    night = Night(tmp_path)

    def run_out() -> None:
        for _ in range(4):
            night.check().tick()
            if night.queue.submitted:
                night.queue.finish_last(JobStatus.FAILED, "it broke")

    run_out()
    run_out()
    assert len(night.queue.submitted) == 1
    night.version = "b"
    night.now = NIGHT.replace(hour=14)
    run_out()
    assert len(night.queue.submitted) == 2
    night.now = NIGHT + timedelta(days=1, hours=12)
    run_out()
    assert len(night.queue.submitted) == 2  # by day, same version
    night.now = NIGHT + timedelta(days=1)
    run_out()
    assert len(night.queue.submitted) == 3
    assert night.check().line()[1] == ["One: it broke"]


def test_switched_off_it_never_starts(tmp_path) -> None:
    night = Night(tmp_path)
    night.on = False
    night.check().tick()
    assert night.check().state() == {}


def test_a_missing_lora_is_a_named_result_and_the_next_job_still_runs(tmp_path) -> None:
    installed = jobs.Installed(lambda: [], lambda: ["detail"], lambda: ["style-xl"])

    def needs_the_lora(job_id: str) -> Any:
        return jobs.pick({"lora": "detial"}, "lora", installed.loras(), "LoRA")

    night = Night(tmp_path, step("one", needs_the_lora), step("two"))
    check = night.check()
    for _ in range(3):
        check.tick()
    night.queue.finish_last()
    check.tick()
    check.tick()

    assert "One: the LoRA detial is not installed" in check.line()[1]
    assert night.queue.submitted[-1].endswith("-two")


def test_names_are_picked_from_what_is_installed() -> None:
    offered = ["base_xl_inpaint", "dream_xl", "klein-4b"]
    assert jobs.pick({}, "sdxl_forge_model", offered, "model") == "dream_xl"
    assert jobs.pick({}, "klein_model", offered, "model") == "klein-4b"
    with pytest.raises(jobs.Missing, match="no model"):
        jobs.pick({}, "zimage_model", offered, "model")
    with pytest.raises(jobs.Missing, match="not known"):
        jobs.pick({}, "lora", None, "LoRA")


def test_there_are_six_jobs_and_two_comparisons(tmp_path) -> None:
    nothing = jobs.Installed(lambda: [], lambda: [], lambda: [])
    steps = jobs.six_jobs({}, nothing, tmp_path, lambda job_id: None)
    assert len([item for item in steps if not item.variant_of]) == 6
    assert [item.part for item in steps if item.variant_of] == ["LoRA", "embedding"]
    assert [item.key for item in steps if item.forge_off] == ["forge-off"]


def test_a_black_picture_and_a_part_that_changes_nothing_are_caught(tmp_path) -> None:
    from PIL import Image

    from src.app.nightly_check import checks

    black, shaded = tmp_path / "black.png", tmp_path / "shaded.png"
    Image.new("RGB", (64, 64)).save(black)
    Image.linear_gradient("L").resize((64, 64)).convert("RGB").save(shaded)

    assert checks.picture_problem(black, (64, 64)) == "the picture is black"
    assert "not 32x32" in checks.picture_problem(shaded, (32, 32))
    assert checks.picture_problem(shaded, (64, 64)) == "the picture has no StableNew tags"
    assert checks.same_picture(shaded, shaded)
    assert not checks.same_picture(shaded, black)
