"""LEARNED-1: reconcile saved plans with History, close any open experiment as abandoned, and the one-off tool.

Hermetic: a temp Experiment Library, a temp jobs.sqlite3 (only ``job_id`` and ``status`` columns are read), no app.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.gui.controllers.learning_loop_loader import LearningLoop
from src.learning import experiment_abandon as abandon
from src.learning import experiment_outcome as eo
from src.learning import phone_open as work
from src.learning.experiment_store import LearningExperimentStore
from tests.learning_v2.test_experiment_outcome_870 import payload as make_payload
from tools import learning_close_stale


def _db(path: Path, rows: dict[str, str]) -> Path:
    connection = sqlite3.connect(path)
    connection.execute("CREATE TABLE jobs (job_id TEXT PRIMARY KEY, status TEXT NOT NULL)")
    connection.executemany("INSERT INTO jobs VALUES (?, ?)", list(rows.items()))
    connection.commit()
    connection.close()
    return path


def _stuck_session(
    store, identity: str, job_ids: tuple[str, ...] = ("gone-1", "gone-2", "gone-3")
) -> dict:
    data = make_payload("ordinary", [5, 6, 7], per=0, experiment_id=identity)
    for variant, job in zip(data["plan"], list(job_ids) + [""] * 3, strict=False):
        variant["status"], variant["job_id"], variant["image_refs"] = "queued", job, []
    store.save_session(display_name=identity, payload=data, experiment_id=identity)
    return data


@pytest.fixture
def library(tmp_path):
    return LearningExperimentStore(tmp_path / "experiments"), tmp_path / "records.jsonl"


def test_a_plan_is_read_as_history_says(tmp_path):
    db = _db(
        tmp_path / "jobs.sqlite3", {"j-done": "completed", "j-bad": "failed", "j-live": "running"}
    )
    data = {
        "plan": [
            {"job_id": j, "status": "queued"} for j in ("j-done", "j-bad", "j-live", "j-gone", "")
        ]
    }
    seen = abandon.reconcile_payload(data, abandon.history_statuses(db))
    assert [v["status"] for v in seen["plan"]] == [
        "completed",
        "failed",
        "queued",
        "cancelled",
        "cancelled",
    ]
    assert data["plan"][0]["status"] == "queued"  # a copy: nothing saved


def test_an_unreadable_history_proves_nothing(tmp_path):
    data = {"plan": [{"job_id": "x", "status": "queued"}]}
    missing = abandon.history_statuses(tmp_path / "none.sqlite3")
    assert abandon.reconcile_payload(data, missing) == data
    assert not abandon.is_stuck(data, missing)


def test_history_is_opened_read_only(tmp_path):
    db = _db(tmp_path / "jobs.sqlite3", {"a": "queued"})
    before = db.read_bytes()
    abandon.history_statuses(db)(["a", "b"])
    assert db.read_bytes() == before


def test_a_stuck_experiment_can_be_closed_as_abandoned_and_undone(library, tmp_path):
    store, records = library
    _stuck_session(store, "stuck-1")
    lookup = abandon.history_statuses(_db(tmp_path / "jobs.sqlite3", {}))
    assert eo.closure_blocker(store.load_session("stuck-1"))  # the old dead end
    [item] = work.survey(store, records, lookup).items
    assert item.abandon and item.state == work.STATE_FINISHED and not item.rateable
    assert work.abandon_one(store, records, "stuck-1", item.revision, lookup=lookup) == "closed"
    block = eo.closure_of(store.load_session("stuck-1"))
    assert (
        block["abandoned"] is True
        and block["note"].startswith(abandon.ABANDON_MARK)
        and block["reason"]
    )
    assert work.survey(store, records, lookup).items == ()
    assert work.abandon_one(store, records, "stuck-1", item.revision, lookup=lookup) == "already"
    assert [c.experiment_id for c in work.survey(store, records, lookup).closed] == ["stuck-1"]
    assert (
        work.reopen_one(store, "stuck-1") == "reopened"
        or eo.closure_of(store.load_session("stuck-1")) is None
    )


def test_a_live_job_is_offered_as_running_and_can_still_be_given_up(library, tmp_path):
    store, records = library
    _stuck_session(store, "live-1", ("j1", "j2", "j3"))
    lookup = abandon.history_statuses(_db(tmp_path / "jobs.sqlite3", {"j1": "queued"}))
    [item] = work.survey(store, records, lookup).items
    assert item.state == work.STATE_RUNNING and item.abandon
    assert work.close_one(store, records, "live-1", item.revision, lookup=lookup) == "closed"
    assert eo.closure_of(store.load_session("live-1"))["abandoned"] is True


def test_a_changed_revision_is_refused_and_nothing_is_written(library, tmp_path):
    store, records = library
    _stuck_session(store, "stuck-2")
    lookup = abandon.history_statuses(_db(tmp_path / "jobs.sqlite3", {}))
    with pytest.raises(work.OpenRefused):
        work.abandon_one(store, records, "stuck-2", "0" * 24, lookup=lookup)
    assert eo.closure_of(store.load_session("stuck-2")) is None


def test_bulk_close_finished_never_takes_a_stuck_one(library, tmp_path):
    store, records = library
    _stuck_session(store, "stuck-3")
    lookup = abandon.history_statuses(_db(tmp_path / "jobs.sqlite3", {}))
    plan = work.survey(store, records, lookup).items
    assert work.close_finished(store, records, plan, work.plan_revision([])).closed == ()


def test_the_pc_pane_acts_on_the_same_experiments(library, tmp_path):
    store, records = library
    _stuck_session(store, "stuck-4")
    loop = SimpleNamespace(
        _experiments_root=store.root if hasattr(store, "root") else tmp_path / "experiments",
        _records=records,
        history_lookup=abandon.history_statuses(_db(tmp_path / "jobs.sqlite3", {})),
    )
    for name in ("_store", "_history"):
        setattr(loop, name, getattr(LearningLoop, name).__get__(loop))
    card = SimpleNamespace(targets=("stuck-4",))
    assert LearningLoop.stuck_experiments(loop, card) == [("stuck-4", "stuck-4")]
    text = LearningLoop.abandon_stuck(loop, card)
    assert text.startswith("Closed 1 ")
    assert abandon.is_abandoned(store.load_session("stuck-4"))
    assert LearningLoop.stuck_experiments(loop, card) == []


def test_the_tool_lists_in_dry_run_and_is_idempotent_on_apply(library, tmp_path, capsys):
    store, records = library
    _stuck_session(store, "stuck-5")
    _stuck_session(store, "alive-5", ("j9", "j9", "j9"))
    db = _db(tmp_path / "jobs.sqlite3", {"j9": "running"})
    args = [
        "--root",
        str(tmp_path / "experiments"),
        "--records",
        str(records),
        "--jobs-db",
        str(db),
    ]
    assert learning_close_stale.main(args + ["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "1 never-finished" in out and "stuck-5" in out and "alive-5" not in out
    assert eo.closure_of(store.load_session("stuck-5")) is None  # a dry run writes nothing
    assert learning_close_stale.main(args + ["--apply"]) == 0
    assert abandon.is_abandoned(store.load_session("stuck-5"))
    assert eo.closure_of(store.load_session("alive-5")) is None
    capsys.readouterr()
    assert learning_close_stale.main(args + ["--apply"]) == 0
    assert "Closing 0 " in capsys.readouterr().out
