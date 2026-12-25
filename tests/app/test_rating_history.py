"""TO-RATE-HISTORY on the PC: the rows from the PC's own records, and how they reach the gateway."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.app import rating_history
from src.app.review_gateway_ratings import HEARTBEAT_SECONDS
from tests.app.test_review_gateway_ratings import PAIR_ANSWERS, Env
from tools import rating_inbox

ROUTE = ("POST", "/sync/v1/rating-history")


def _state(folder: Path, task_id: str, **state: Any) -> None:
    path = folder / "state" / f"{task_id}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state), encoding="utf-8")


def _manifest(created_at: str = "2026-11-01T10:00:00Z", **changes: Any) -> dict[str, Any]:
    return {"title": "Placeholder", "created_at": created_at, "items": [{}, {}], **changes}


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    path = tmp_path / "gateway" / "rating_tasks"
    path.mkdir(parents=True)
    return path


@pytest.fixture
def env(tmp_path: Path):
    environment = Env(tmp_path)
    yield environment
    environment.rig.close()


def test_records_without_the_new_fields_still_make_a_row(folder: Path) -> None:
    applied = {"s": {"reason": "", "at": "2026-11-02T09:00:00.5Z"}}
    _state(folder, "phone-set", status="done", manifest=_manifest(), submissions=applied)
    _state(folder, "desk-set", status="done", manifest=_manifest("2026-11-03T10:00:00Z"))
    _state(folder, "open-set", status="open", manifest=_manifest("2026-11-04T10:00:00Z"))
    _state(folder, "never-sent", status="done")
    (folder / "state" / "broken.json").write_text("{", encoding="utf-8")

    found = rating_history.rows(folder)

    assert [row["task_id"] for row in found] == ["open-set", "desk-set", "phone-set"]
    waiting, desk, phone = found
    assert (waiting["status"], waiting["answered_at"]) == ("open", "")
    assert (
        desk["status"] == "read" and desk["answered_at"]
    )  # rated on the PC: nobody has to read it
    assert (phone["sent_at"], phone["answered_at"], phone["items"]) == (
        "2026-11-01T10:00:00Z",
        "2026-11-02T09:00:00Z",
        2,
    )
    assert rating_history.outcome_text(phone) == "Answered, nobody has read it yet"
    assert rating_history.outcome_text(waiting) == "Not answered"


def test_what_came_of_it_is_shown_and_searched(folder: Path) -> None:
    for task_id in ("set-one", "set-two"):
        applied = {"s": {"reason": "", "at": "2026-11-02T09:00:00Z"}}
        _state(folder, task_id, status="done", manifest=_manifest(), submissions=applied)
    rating_inbox.write_outcome(folder, "set-one", "Recipe B is\n the default now.")

    found = rating_history.rows(folder)

    [row] = rating_history.search(found, "default RECIPE")
    assert (row["task_id"], row["status"]) == ("set-one", "outcome")
    assert rating_history.outcome_text(row) == "Recipe B is the default now."
    assert rating_history.search(found, " ") == found


def _after(env: Env, seconds: float) -> int:
    """One step later; how many history requests it made."""

    env.transport.calls.clear()
    env.time += seconds
    env.step()
    return env.transport.calls.count(ROUTE)


def _history(env: Env) -> list[dict[str, Any]]:
    return env.rig.phone.get("/api/rating/history").json()["rows"]


def test_the_phones_history_follows_the_pcs_records(env: Env) -> None:
    env.phone()
    env.register_pairs()
    env.step()
    _after(env, 61)
    [row] = _history(env)
    assert (row["task_id"], row["status"], row["items"]) == ("demo-pairs", "open", 2)
    state = json.loads((env.folder / "state" / "demo-pairs.json").read_text(encoding="utf-8"))
    assert row["sent_at"] == state["sent_at"][:19] + "Z"  # the row keeps whole seconds

    env.answer_and_submit("demo-pairs", PAIR_ANSWERS)
    env.step()
    assert _after(env, 61) == 1
    assert _history(env)[0]["status"] == "unread"

    rating_inbox.write_outcome(env.folder, "demo-pairs", "The first arm won.")
    assert _after(env, 61) == 1
    [row] = _history(env)
    assert (row["status"], row["outcome"]) == ("outcome", "The first arm won.")
    assert row["sent_at"] == state["sent_at"][:19] + "Z"


def test_only_changes_are_sent_and_a_gateway_that_lost_them_gets_all_again(env: Env) -> None:
    env.phone()
    env.register_pairs()
    env.step()
    _after(env, 61)
    assert _after(env, 61) == 0  # nothing changed

    with env.rig.gateway.store.write() as db:
        db.execute("DELETE FROM rating_history")
    assert _history(env) == []
    assert _after(env, HEARTBEAT_SECONDS + 1) == 1  # asks how many are held
    assert _after(env, 61) == 1
    assert [row["task_id"] for row in _history(env)] == ["demo-pairs"]
