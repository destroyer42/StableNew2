"""FARM-2B: a hold about this PC's engines, models or graphics card acts on this PC's jobs only. Fakes only: no Mac."""

from __future__ import annotations

from collections.abc import Callable
from itertools import permutations
from types import SimpleNamespace

import pytest

from src.app.phone_control.sections_queue import _held
from src.app.site_phone_queue import PhoneQueueView
from src.controller.app_controller_services.dispatch_hold_status import describe_dispatch_hold
from src.queue.admission_holds import GPU_PROBE_OWNER
from src.queue.backend_dependency import BackendDependency, classify_job
from src.queue.batch_membership import BATCH_SCHEMA, BatchKey, BatchKind
from src.queue.job_model import Job, JobPriority, JobStatus
from src.queue.job_model_key import job_model
from src.queue.job_queue import JobQueue
from src.queue.job_repository import JobRepository
from src.queue.serial_attempt import CONSENT_KEY, worker_of_job
from src.services.queue_idle_report import idle_reason
from tests.helpers.njr_factory import make_queue_job, make_stage_config
from tests.queue.test_comfy_forge_coldstart_handoff import (  # noqa: F401 - make_stack is a fixture
    World,
    make_stack,
)
from tests.queue.test_video_backend_hold_auto_recheck import build, place

BATCH = "b1"
FORGE = {"image": {"backend_id": "forge_webui"}}
CLIP = {
    "video_workflow": {
        "video_execution": {"backend_id": "comfy", "workflow_id": "wan", "workflow_version": "1"}
    }
}


def _picture(name: str, metadata: dict | None = None, **fields) -> Job:
    return make_queue_job(name, backend_options=FORGE, extra_metadata=metadata, **fields)


def _clip(name: str, metadata: dict | None = None, **fields) -> Job:
    chain = [make_stage_config("video_workflow")]
    return make_queue_job(name, stage_chain=chain, config=CLIP, extra_metadata=metadata, **fields)


def _consent(name: str, target: str) -> dict:
    return {CONSENT_KEY: {"target": target, "job_id": name}}


#: The Mac jobs have the same model, engine and stages as this PC's, so only their worker can make a difference.
MAKE: dict[str, Callable[..., Job]] = {
    "pc_picture": _picture,
    "pc_clip": _clip,
    "mac_picture": lambda name, **f: _picture(name, _consent(name, "mac_image"), **f),
    "mac_clip": lambda name, **f: _clip(name, _consent(name, "mac_pilot"), **f),
    "unreadable": lambda name, **f: _picture(name, _consent("another job", "mac_image"), **f),
}
MAC = {"mac_picture", "mac_clip"}


def _engine_hold(
    owner: str, **fields
) -> tuple[Callable[[JobQueue], object], Callable[[JobQueue], object]]:
    return (
        lambda q: q.hold_admission_dispatch(reason="x", until_restart=True, owner=owner, **fields),
        lambda q: q.release_admission_dispatch(owner),
    )


def _model_hold(kind: str, comfy: bool):
    key, label = job_model(MAKE[kind]("model"))
    assert key

    def put(q: JobQueue):
        q.hold_model_dispatch(
            reason="x", model_key=key, model=label, owner="model", comfy_only=comfy
        )
        return q.admission_hold_infos("model")  # placing it answers nothing

    return put, lambda q: q.release_admission_dispatch("model")


#: name -> (place, release, the readable jobs it keeps back)
HOLDS = {
    "webui_outage": (
        lambda q: q.hold_webui_dispatch(reason="offline"),
        lambda q: q.release_webui_dispatch(),
        {"pc_picture"},
    ),
    "comfyui": (*_engine_hold("comfy", comfy_only=True), {"pc_clip"}),
    "failure_brake_forge": (*_engine_hold("forge", webui_only=True), {"pc_picture"}),
    "model_on_forge": (*_model_hold("pc_picture", False), {"pc_picture"}),
    "model_on_comfyui": (*_model_hold("pc_clip", True), {"pc_clip"}),
    "gpu_quarantine": (
        lambda q: q.quarantine_gpu_dispatch({"incident_id": "gpu-1"}),
        lambda q: q.release_gpu_quarantine("gpu-1"),
        {"pc_picture", "pc_clip"},
    ),
    "gpu_probe": (
        lambda q: q.hold_admission_dispatch(
            reason="no answer", until_restart=True, owner=GPU_PROBE_OWNER
        ),
        lambda q: q.release_admission_dispatch(GPU_PROBE_OWNER),
        {"pc_picture", "pc_clip"},
    ),
}


def _switch_routes_on(queue: JobQueue) -> None:
    for target in ("mac_image", "mac_pilot"):
        route = SimpleNamespace(target_id=target, accepts=lambda _record: True)
        queue.serial_routes.switch(target, route)


def _queue(*kinds: str, **fields) -> JobQueue:
    queue = JobQueue(repository=JobRepository(":memory:"))
    _switch_routes_on(queue)
    for kind in kinds:
        queue.submit(MAKE[kind](kind, **fields))
    return queue


def _next(queue: JobQueue, worker: str | None = None) -> str | None:
    job = queue.peek_next_dispatch_candidate(worker)
    return job.job_id if job else None


def _claim(queue: JobQueue) -> str | None:
    job = queue.claim_next_job()
    return job.job_id if job else None


# 1. Which computer a job belongs to ---------------------------------------------------------------------------------


def test_the_classifier_answers_not_on_this_pc_for_every_mac_job_and_never_for_an_unreadable_one():
    assert {kind: worker_of_job(make(kind)) for kind, make in MAKE.items()} == {
        "pc_picture": "local",
        "pc_clip": "local",
        "mac_picture": "mac",
        "mac_clip": "mac",
        "unreadable": "unreadable",
    }
    found = {kind: classify_job(make(kind)) for kind, make in MAKE.items()}
    away = {k for k, a in found.items() if a.dependency is BackendDependency.NOT_ON_THIS_PC}
    assert away == MAC
    assert {k for k, a in found.items() if a.held_by_gpu_loss} == set(MAKE) - MAC
    assert not any(found[kind].held_by_webui_outage for kind in MAC)


# 2. Each hold against each kind of job -------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", MAKE)
@pytest.mark.parametrize("name", HOLDS)
def test_each_hold_keeps_back_only_this_pcs_jobs_and_its_release_lets_them_go(name, kind):
    put, release, covered = HOLDS[name]
    queue = _queue(kind)
    assert put(queue)
    held = kind in covered or kind == "unreadable"  # an unreadable job has no route: always held

    assert queue.is_job_held(kind) is held
    # The preview leaves the WebUI hold out on purpose, so that a runtime can be started for the job behind it.
    shown = kind if name == "webui_outage" and kind in covered else None if held else kind
    assert _next(queue) == shown
    assert _claim(queue) == (None if held else kind)

    assert release(queue)
    if held:
        after = None if kind == "unreadable" else kind
        assert _next(queue) == after
        assert _claim(queue) == after


def test_an_unreadable_job_is_held_by_the_graphics_card_holds_as_before():
    queue = _queue("unreadable")
    HOLDS["gpu_quarantine"][0](queue)
    HOLDS["gpu_probe"][0](queue)
    assert queue.is_job_held_by_gpu_loss("unreadable")
    assert queue.dispatch_summary()["held_gpu_probe"] == 1


@pytest.mark.parametrize(("first", "second"), permutations(HOLDS, 2))
def test_two_holds_at_once_need_both_releases_and_never_reach_the_mac(first, second):
    queue = _queue(*MAKE)
    HOLDS[first][0](queue)
    HOLDS[second][0](queue)
    both = HOLDS[first][2] | HOLDS[second][2]
    assert {k for k in MAKE if queue.is_job_held(k)} == both | {"unreadable"}

    assert HOLDS[first][1](queue)
    assert {k for k in MAKE if queue.is_job_held(k)} == HOLDS[second][2] | {"unreadable"}
    assert HOLDS[second][1](queue)
    assert {k for k in MAKE if queue.is_job_held(k)} == {"unreadable"}


def test_a_mac_job_passes_the_held_pc_jobs_which_keep_their_place():
    queue = _queue(*MAKE)
    HOLDS["gpu_quarantine"][0](queue)
    order = [job.job_id for job in queue.list_active_jobs_ordered()]

    assert _next(queue) == _claim(queue) == "mac_picture"

    waiting = [j.job_id for j in queue.list_active_jobs_ordered() if j.status is JobStatus.QUEUED]
    assert waiting == [name for name in order if name != "mac_picture"]
    assert worker_of_job(queue.get_job("pc_picture")) == "local"  # nothing changes computer


# 3. What stops every job, on both computers --------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["pc_picture", "pc_clip", "mac_picture", "mac_clip"])
@pytest.mark.parametrize(
    ("put", "release"),
    [
        (lambda q: q.pause(), lambda q: q.resume()),
        (lambda q: q.hold_dispatch_for_update(reason="x"), lambda q: q.release_update_hold()),
        (lambda q: q.fence_dispatch(), None),
    ],
    ids=["pause", "update", "shutdown"],
)
def test_pause_update_hold_and_shutdown_stop_both_computers(kind, put, release):
    queue = _queue(kind)
    put(queue)
    assert _next(queue) is None and _next(queue, "local") is None and _claim(queue) is None
    if release is not None:
        release(queue)
        assert _next(queue) == _claim(queue) == kind


def test_a_held_batch_holds_its_mac_job_too():
    batch = {
        "schema": BATCH_SCHEMA,
        "batch_kind": BatchKind.VIDEO_WORKFLOW.value,
        "batch_id": BATCH,
        "source_index": 0,
        "source_count": 1,
    }
    queue = _queue()
    queue.submit(_clip("clip", {**_consent("clip", "mac_pilot"), "batch": batch}))
    token = BatchKey(BatchKind.VIDEO_WORKFLOW, BATCH).to_token()
    assert queue.hold_batch(token)
    assert _next(queue) is None and _claim(queue) is None
    assert queue.release_batch(token)
    assert _next(queue) == _claim(queue) == "clip"


def test_an_open_attempt_on_the_mac_still_holds_every_job_and_the_reservation():
    queue = _queue(*MAKE)
    queue._serial_attempt_ids = {"sent before"}
    assert all(queue.is_job_held(kind) for kind in MAKE)
    assert _next(queue) is None and _next(queue, "local") is None
    assert not queue.try_reserve_dispatch()


# 4. The preview and the reservation for this PC ----------------------------------------------------------------------


def test_the_preview_for_this_pc_looks_past_a_job_of_the_mac():
    queue = _queue("mac_picture", "mac_clip", "unreadable", "pc_picture")
    assert _next(queue) == "mac_picture"
    assert _next(queue, "local") == "pc_picture"
    HOLDS["gpu_quarantine"][0](queue)
    assert _next(queue) == "mac_picture" and _next(queue, "local") is None


def test_a_reservation_closes_this_pc_only():
    queue = _queue("pc_picture", "mac_picture", "mac_clip")
    assert queue.try_reserve_dispatch() and not queue.try_reserve_dispatch()

    assert queue.mark_running("pc_picture") is None
    assert _next(queue, "local") is None
    assert _next(queue) == _claim(queue) == "mac_picture"
    queue.mark_completed("mac_picture", {"success": True})
    assert _next(queue) == _claim(queue) == "mac_clip"
    queue.mark_completed("mac_clip", {"success": True})
    assert _next(queue) is None and _claim(queue) is None

    queue.release_dispatch_reservation()
    assert _next(queue) == _claim(queue) == "pc_picture"


def test_a_job_on_the_mac_does_not_refuse_the_reservation_and_one_on_this_pc_does():
    queue = _queue("mac_picture", "pc_picture")
    assert _claim(queue) == "mac_picture"
    assert queue.try_reserve_dispatch()
    queue.release_dispatch_reservation()
    queue.mark_completed("mac_picture", {"success": True})
    assert _claim(queue) == "pc_picture"
    assert not queue.try_reserve_dispatch()


def test_no_low_job_overtakes_a_pc_job_that_waits_for_the_lent_slot():
    queue = _queue("pc_picture")
    queue.submit(MAKE["mac_picture"]("later", priority=JobPriority.LOW))
    assert queue.try_reserve_dispatch()
    assert _next(queue) is None and _claim(queue) is None
    queue.release_dispatch_reservation()
    assert _next(queue) == _claim(queue) == "pc_picture"


def test_comfyui_is_checked_again_while_a_mac_job_waits():
    queue, hold, clock, calls = build([True])
    _switch_routes_on(queue)
    queue.submit(MAKE["pc_clip"]("pc_clip"))
    queue.submit(MAKE["mac_clip"]("mac_clip"))
    place(queue, hold)

    clock.fire()

    assert len(calls) == 1 and queue.admission_hold_info() is None
    assert not queue.is_job_held("pc_clip")


# 5. Forge is not started for, or in front of, a job of the Mac -------------------------------------------------------


def test_forge_is_started_for_the_pc_picture_only_once_it_is_next(make_stack):  # noqa: F811
    world = World(forge_up=False)
    stack = make_stack(world)
    _switch_routes_on(stack.queue)
    stack.submit(MAKE["mac_picture"]("mac_picture"), MAKE["pc_picture"]("pc_picture"))

    assert stack.coordinator.prepare_next_dispatch(force=True) == "not_applicable"
    assert world.launches == 0 and not stack.queue.is_webui_held()
    assert _claim(stack.queue) == "mac_picture"
    stack.queue.mark_completed("mac_picture", {"success": True})

    assert stack.coordinator.prepare_next_dispatch(force=True) == "started"
    assert world.launches == 1


# 6. The texts name the right cause and computer ----------------------------------------------------------------------


def test_the_pc_line_says_that_the_problem_is_on_this_pc_only():
    queue = _queue("pc_picture", "mac_picture")
    HOLDS["gpu_quarantine"][0](queue)
    text = describe_dispatch_hold(queue)
    assert text.startswith("1 can still run")
    assert "1 held by the GPU device-loss quarantine" in text
    assert "on this PC only, so jobs for the Mac go on" in text

    assert _claim(queue) == "mac_picture"
    assert "jobs for the Mac go on" not in describe_dispatch_hold(queue)  # none waits any more


def test_no_text_blames_this_pc_for_a_mac_job():
    queue = _queue("mac_picture")
    for name in ("gpu_quarantine", "gpu_probe", "webui_outage", "comfyui"):
        HOLDS[name][0](queue)
    assert describe_dispatch_hold(queue) == ""
    assert _held(queue, runtime=True, video=True) == ""

    queue.serial_routes.switch("mac_image", None)
    service = SimpleNamespace(job_queue=queue)
    assert "for the Mac: its route is off" in idle_reason(service)
    assert "waiting for the Mac: its route is off" in describe_dispatch_hold(queue)


def test_the_phone_names_a_pc_problem_beside_a_pc_job_only():
    queue = _queue("pc_picture", "mac_picture")
    HOLDS["gpu_quarantine"][0](queue)
    view = PhoneQueueView(queue.repository, SimpleNamespace(queue=queue))
    assert view._queued_cause("pc_picture") == "gpu_quarantine"
    assert view._queued_cause("mac_picture") is None
    assert _held(queue) == "gpu"
