"""REWORK-FAILED-STUCK on the gateway: a rework that failed or was cancelled gives its picture back, undecided."""

from __future__ import annotations

import pytest

from .test_rework import items, queue, result_of, state, world

__all__ = ["world"]

FAILED = {"outcome": "failed", "reason": "Out of memory"}
CANCELLED = {"outcome": "cancelled"}


def rework(rig, *job_ids: str, **receipt) -> None:
    record = queue(rig)
    rig.outbox()
    answer = rig.acknowledge(record, "applied", receipt={"job_ids": list(job_ids), **receipt})
    assert answer.is_success, answer.text


def end(rig, **ends) -> int:
    jobs = [{"job_id": name.replace("_", "-"), "end": told} for name, told in ends.items()]
    body = {
        "schema_version": "stablenew.review-gateway-sync.v1",
        "type": "rework_ends",
        "jobs": jobs,
    }
    response = rig.sync.post("/sync/v1/rework-ends", json=body)
    assert response.status_code == 200, response.text
    return response.json()["ended"]


def shown(rig) -> dict:
    return items(rig)[rig.original["library_id"]]


@pytest.mark.parametrize("told", [FAILED, CANCELLED])
def test_the_picture_is_undecided_again_and_says_why(world, told) -> None:
    rework(world, "job-1")
    assert state(world) == "rework" and "rework_ended" not in shown(world)

    assert end(world, job_1=told) == 1

    assert state(world) == "undecided"
    assert shown(world)["rework_ended"] == told
    [run] = world.phone.get("/api/runs").json()["runs"]
    assert (run["undecided"], run["rework"]) == (1, 0)


def test_the_same_end_told_twice_changes_nothing(world) -> None:
    rework(world, "job-1")
    assert end(world, job_1=FAILED) == 1
    before = shown(world)
    assert end(world, job_1=CANCELLED) == 0
    assert shown(world) == before


def test_an_end_told_before_the_answer_counts_when_the_answer_comes(world) -> None:
    assert end(world, job_1=FAILED) == 1
    rework(world, "job-1")
    assert state(world) == "undecided"


def test_a_picture_decided_meanwhile_keeps_its_decision(world) -> None:
    rework(world, "job-1")
    world.decide(world.original, "keep")
    end(world, job_1=FAILED)
    assert state(world) == "pending" and "rework_ended" not in shown(world)


def test_of_several_reworks_the_last_one_running_keeps_it_in_rework(world) -> None:
    rework(world, "job-1")
    rework(world, "job-2", "job-3")
    end(world, job_1=FAILED, job_2=CANCELLED)
    assert state(world) == "rework" and "rework_ended" not in shown(world)
    end(world, job_3=FAILED)
    assert state(world) == "undecided"


def test_a_new_rework_takes_the_note_away(world) -> None:
    rework(world, "job-1")
    end(world, job_1=FAILED)
    rework(world, "job-2")
    assert state(world) == "rework" and "rework_ended" not in shown(world)


def test_a_result_that_came_back_leaves_the_original_in_rework(world) -> None:
    rework(world, "job-1", "job-2")
    result_of(world, world.original)
    end(world, job_1=FAILED)
    assert state(world) == "rework"


def test_a_request_with_more_jobs_than_it_lists_is_never_said_to_have_ended(world) -> None:
    rework(world, "job-1", job_ids_truncated=True)
    end(world, job_1=FAILED)
    assert state(world) == "rework"
