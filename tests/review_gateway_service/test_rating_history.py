"""TO-RATE-HISTORY on the gateway: the list of every sent set, and finished sets put away by hand."""

from __future__ import annotations

from typing import Any

from tests.review_gateway_service import rating_samples as samples
from tests.review_gateway_service.conftest import SCHEMA_VERSION, Rig


def row(number: int, **changes: Any) -> dict[str, Any]:
    return {
        "task_id": f"set-{number:03d}",
        "title": f"Placeholder {number}",
        "sent_at": f"2026-11-{1 + number // 24:02d}T{number % 24:02d}:00:00Z",
        "answered_at": "",
        "items": 2,
        "status": "open",
        "outcome": "",
        **changes,
    }


def send(rig: Rig, *rows: dict[str, Any]) -> Any:
    body = {"schema_version": SCHEMA_VERSION, "type": "rating_history", "rows": list(rows)}
    return rig.sync.post("/sync/v1/rating-history", json=body)


def history(rig: Rig, query: str = "") -> dict[str, Any]:
    response = rig.phone.get(f"/api/rating/history{query}")
    assert response.status_code == 200, response.text
    return response.json()


def listed(rig: Rig) -> list[dict[str, Any]]:
    return rig.phone.get("/api/rating/tasks").json()["tasks"]


def archive(rig: Rig, task_id: str, archived: Any = True) -> Any:
    return rig.phone.post(f"/api/rating/tasks/{task_id}/archive", json={"archived": archived})


def finished(rig: Rig, task_id: str) -> None:
    samples.publish(rig, samples.pair_task(task_id))
    rig.sync.post("/sync/v1/rating-tasks", json=samples.pair_task(task_id, state="done"))


def test_the_history_comes_in_pages_newest_first(rig: Rig) -> None:
    rig.pair()
    assert history(rig) == {"rows": [], "total": 0}
    assert send(rig, *(row(n) for n in range(40))).json() == {"held": 40}

    first, second = history(rig), history(rig, "?offset=30")

    assert (len(first["rows"]), first["total"]) == (30, 40)
    assert first["rows"][0] == row(39)
    ids = [one["task_id"] for one in first["rows"] + second["rows"]]
    assert ids == [f"set-{n:03d}" for n in reversed(range(40))]


def test_a_row_is_replaced_and_found_by_its_words(rig: Rig) -> None:
    rig.pair()
    send(rig, row(1), row(2))
    said = row(1, status="outcome", outcome="The Second recipe became the default, 100% sure.")
    assert send(rig, said).json() == {"held": 2}
    assert send(rig).json() == {"held": 2}  # no rows only asks how many

    assert history(rig, "?q=RECIPE%20second") == {"rows": [said], "total": 1}
    assert history(rig, "?q=set-002")["total"] == 1
    assert history(rig, "?q=recipe%20set-002")["total"] == 0
    assert history(rig, "?q=0%25%20sure")["total"] == 1
    assert history(rig, "?q=_")["total"] == 0  # a sign is only that sign


def test_a_bad_question_or_row_is_refused(rig: Rig) -> None:
    assert rig.phone.get("/api/rating/history").status_code == 401
    rig.pair()
    for query in ("?offset=-1", "?offset=x", f"?q={'a' * 101}"):
        assert rig.phone.get(f"/api/rating/history{query}").status_code == 422
    assert send(rig, row(1, path="x")).status_code == 422
    assert send(rig, *(row(n) for n in range(41))).status_code == 422


def test_the_history_outlives_the_clean_up_of_finished_sets(rig: Rig) -> None:
    rig.pair()
    finished(rig, "demo-pairs")
    send(rig, row(1, task_id="demo-pairs", status="unread", answered_at="2026-11-25T12:00:00Z"))
    assert archive(rig, "demo-pairs").status_code == 200

    rig.clock.advance(days=15)
    rig.gateway.retention()

    assert listed(rig) == []
    assert [one["task_id"] for one in history(rig)["rows"]] == ["demo-pairs"]


def test_a_finished_set_is_put_away_and_brought_back(rig: Rig) -> None:
    samples.publish(rig, samples.pair_task("demo-open"))
    finished(rig, "demo-done")
    assert archive(rig, "demo-done").status_code == 401
    rig.pair()

    assert archive(rig, "demo-done").json() == {"archived": True}
    assert archive(rig, "demo-done").status_code == 200  # twice is once
    assert [task["task_id"] for task in listed(rig)] == ["demo-open"]
    assert archive(rig, "demo-done", False).status_code == 200
    assert [task["task_id"] for task in listed(rig)] == ["demo-open", "demo-done"]

    assert archive(rig, "demo-open").status_code == 409  # never a set that is still to be rated
    assert archive(rig, "no-such-set").status_code == 404
    assert archive(rig, "demo-done", "yes").status_code == 422


def test_open_sets_come_first_and_only_the_last_days_are_recent(rig: Rig) -> None:
    rig.pair()
    finished(rig, "demo-old")
    rig.clock.advance(days=5)
    finished(rig, "demo-new")
    samples.publish(rig, samples.pair_task("demo-open"))

    tasks = listed(rig)

    assert tasks[0]["task_id"] == "demo-open" and "recent" not in tasks[0]
    assert {one["task_id"]: one["recent"] for one in tasks[1:]} == {
        "demo-old": False,
        "demo-new": True,
    }
