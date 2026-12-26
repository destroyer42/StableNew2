"""The nightly check with stand-ins: when it starts, what it leaves alone, and how a missing name is reported."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.api.webui_display_facts import WebUIDisplayFacts
from src.app.nightly_check import compose, jobs
from src.app.nightly_check.service import NightlyCheck
from src.controller.webui_outage_coordinator import WebUIHealth
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_MODEL_NAME, validate_klein_comfy_njr
from src.queue.job_model import JobStatus
from tests.queue.test_comfy_forge_coldstart_handoff import (
    Stack,
    World,
    all_completed,
    forge,
    wait_for,
)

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
        self.outputs: list[str] = []
        self.steps = list(steps) or [step("one")]

    def check(self) -> NightlyCheck:
        """A fresh one, as after a restart: everything it knows is on disk."""

        return NightlyCheck(
            self.tmp_path / "state",
            self.tmp_path / "out",
            job_service=self.queue,
            steps=lambda: self.steps,
            outputs_of=lambda job_id: self.outputs,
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
    offered = ["base_xl_inpaint", "dream_xl", "klein-4b-comfy"]
    assert jobs.pick({}, "sdxl_forge_model", offered, "model") == "dream_xl"
    assert jobs.pick({}, "klein_model", offered, "model") == "klein-4b-comfy"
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


class Forge:
    """A process manager's side of a deliberate stop."""

    owns_process = True
    autostart_enabled = True

    def __init__(self) -> None:
        self.display_facts = WebUIDisplayFacts()
        self.running = True
        self.starts = 0

    def is_running(self) -> bool:
        return self.running

    def stop_webui(self) -> bool:
        self.running = False
        self.display_facts.ended(stopping=True, exit_code=0)
        return True

    def start(self) -> None:
        self.running = True
        self.starts += 1

    def restart_webui(self, **_kwargs: Any) -> bool:
        raise AssertionError("a deliberate stop is not an outage")


def test_forge_is_stopped_as_planned_and_started_again() -> None:
    manager = Forge()
    restore = compose.forge_off(manager)
    assert not manager.running
    assert manager.display_facts.last_stop_reason == "nightly_check"
    assert manager.display_facts.last_crash_note is None
    restore()
    assert manager.starts == 1


@pytest.mark.parametrize("flag", ["owns_process", "autostart_enabled"])
def test_a_forge_the_queue_could_not_start_again_is_left_on(flag) -> None:
    manager = Forge()
    setattr(manager, flag, False)
    with pytest.raises(jobs.Missing, match="left on"):
        compose.forge_off(manager)
    assert manager.running


def test_a_forge_job_that_arrives_while_forge_is_off_starts_it_without_an_outage(tmp_path) -> None:
    world = World(forge_up=True)
    stack = Stack(tmp_path, world)
    try:
        compose.forge_off(stack.manager)
        assert not world.webui_up
        assert not stack.queue.is_webui_held()
        stack.submit(forge("F1"))
        stack.start()
        wait_for(lambda: all_completed(stack, "F1"))
        assert world.launches == 1
        assert world.posts == ["F1"]
        assert not stack.queue.is_webui_held()
        assert stack.coordinator.snapshot()["status"] == WebUIHealth.HEALTHY.value
    finally:
        stack.close()


def test_forge_is_left_off_while_another_job_waits(tmp_path) -> None:
    night = Night(tmp_path, jobs.Step("off", "Off", step("off").build, forge_off=True))
    restored: list[bool] = []
    check = night.check()
    check._forge_off = lambda: lambda: restored.append(True)
    check.tick()
    check.tick()
    night.queue.finish_last()
    night.queue.waiting = [object()]
    check.tick()
    assert restored == []


def test_a_forge_off_job_that_waited_through_a_restart_is_not_reported_as_proven(
    tmp_path, monkeypatch
) -> None:
    night = Night(tmp_path, jobs.Step("off", "Off", step("off").build, forge_off=True))
    first = night.check()
    first._forge_off = lambda: lambda: None
    first.tick()
    first.tick()
    night.queue.finish_last()
    (tmp_path / "clip.mp4").write_bytes(b"clip")
    night.outputs = [str(tmp_path / "clip.mp4")]
    monkeypatch.setattr("src.app.nightly_check.checks.clip_problem", lambda path: "")
    again = night.check()
    again._forge_off = first._forge_off
    again.tick()
    again.tick()
    assert again.line()[1] == ["Off: the app restarted, so Forge off was not proven"]


def test_the_checks_files_are_outside_the_output_root(tmp_path, monkeypatch) -> None:
    """So the Output index, and with it Review, the daily ten and To Rate, never sees them."""

    root = tmp_path / "output"
    monkeypatch.setattr("src.review.archive.configured_output_root", lambda manager: root)
    check = compose.build_nightly_check(
        SimpleNamespace(job_service=Queue()), folder=tmp_path / "state"
    )
    assert not check.output_root.is_relative_to(root.resolve())


def test_the_picture_a_job_recorded_is_found(tmp_path, monkeypatch) -> None:
    """A picture job names its files as variants, a clip job in its metadata; the check reads both."""

    monkeypatch.setattr(
        "src.review.archive.configured_output_root", lambda manager: tmp_path / "output"
    )
    queue = Queue()
    picture, clip = tmp_path / "made.png", tmp_path / "made.mp4"
    Image.new("RGB", (64, 64), "green").save(picture)
    clip.write_bytes(b"clip")
    queue.entries["picture"] = SimpleNamespace(
        result={"success": True, "variants": [{"path": str(picture)}], "metadata": {}}
    )
    queue.entries["clip"] = SimpleNamespace(
        result={"variants": [], "metadata": {"video_primary_artifact": {"primary_path": str(clip)}}}
    )
    check = compose.build_nightly_check(
        SimpleNamespace(job_service=queue), folder=tmp_path / "state"
    )
    assert check._outputs_of("picture") == [str(picture)]
    assert check._outputs_of("clip") == [str(clip)]


def test_each_job_names_the_engine_it_is_there_to_prove(tmp_path, monkeypatch) -> None:
    """ "Automatic" would move SDXL to ComfyUI, and the Forge job would then prove nothing about Forge."""

    monkeypatch.setattr(jobs, "image_record", lambda job_id, out, **options: options)
    installed = jobs.Installed(
        lambda: ["dream_xl", "klein-4b-comfy", "z_image"], lambda: ["detail"], lambda: ["style-xl"]
    )
    steps = jobs.six_jobs({}, installed, tmp_path, lambda job_id: None)
    engines = {
        item.key: item.build(item.key).get("engine", "") for item in steps if item.key != "wan"
    }
    assert engines == {
        "forge": "forge_webui",
        "comfy": "comfyui",
        "comfy-no-lora": "comfyui",
        "comfy-no-embedding": "comfyui",
        "klein": "comfyui",
        "zimage": "",
        "forge-off": "comfyui",
    }


def test_the_klein_job_is_one_that_comfyui_takes(tmp_path) -> None:
    """Klein is listed twice, once for each engine; the Forge entry was picked and the job failed at its start."""

    offered = ["flux-2-klein-4b-fp8 [abc].safetensors", KLEIN_COMFY_MODEL_NAME]
    installed = jobs.Installed(lambda: offered, lambda: [], lambda: [])
    steps = {item.key: item for item in jobs.six_jobs({}, installed, tmp_path, lambda job_id: None)}
    record = steps["klein"].build("nightly-klein")
    validate_klein_comfy_njr(record)
    assert record.base_model == KLEIN_COMFY_MODEL_NAME
