"""PHONE-SECTIONS-SLOW: what a phone section worked out before is not worked out again while nothing behind it changed.

Counted calls, never a clock: how often a picture is read and proven, the evidence derived and History asked.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest

from src.app.phone_control import learned, learning, learning_source
from src.app.phone_control.learning_start import find_starts
from src.app.phone_control.sitting_marks import SittingMarks
from src.gui.controllers.learning_loop_loader import LearningLoop
from src.learning import experiment_abandon as abandon
from src.learning import experiment_outcome as eo
from src.learning import phone_open as work
from src.learning.experiment_store import LearningExperimentStore
from tests.app.test_phone_control_learned import LoopEnv
from tests.app.test_phone_control_learning_source import (  # noqa: F401 - env is a fixture
    env,  # noqa: F401
    made,
    pack_record,
    publish,
    txt2img_variant,
)
from tests.learning_v2.test_experiment_outcome_870 import payload as make_payload

MODEL = "test.safetensors"


def _counted(monkeypatch, owner: Any, name: str) -> list[Any]:
    calls: list[Any] = []
    real = getattr(owner, name)

    def counting(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, counting)
    return calls


def _picture(env, job_id: str) -> Path:  # noqa: F811
    path = env.root / "Pipeline" / job_id / "txt2img_a.png"
    made(env, pack_record(job_id), [path], [txt2img_variant(path)])
    publish(env, path)
    return path


# -- learned: the start pictures ------------------------------------------------------------------------------------


def test_a_proven_picture_is_not_read_again_after_another_job_finished(env, monkeypatch):  # noqa: F811
    first = _picture(env, "job-first")
    proven = _counted(monkeypatch, learning_source, "test_source")
    read = _counted(monkeypatch, Path, "read_bytes")
    before = find_starts(env.context, MODEL)
    assert [call[1] for call in proven] == [first]
    assert first in [call[0] for call in read]

    assert find_starts(env.context, MODEL) == before
    second = _picture(env, "job-second")
    proven.clear()
    read.clear()
    after = find_starts(env.context, MODEL)

    assert {start.job_id for start in after} == {"job-first", "job-second"}
    assert [call[1] for call in proven] == [second]
    assert first not in [call[0] for call in read]


def test_a_changed_picture_or_history_row_is_proven_again(env, monkeypatch):  # noqa: F811
    path = _picture(env, "job-one")
    [found] = find_starts(env.context, MODEL)
    proven = _counted(monkeypatch, learning_source, "test_source")

    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
    assert find_starts(env.context, MODEL) == [found]
    assert len(proven) == 1

    with env.repository.transaction() as db:
        db.execute("UPDATE jobs SET updated_at = '2030-01-01T00:00:00' WHERE job_id = 'job-one'")
    assert find_starts(env.context, MODEL) == [found]
    assert len(proven) == 2

    path.write_bytes(path.read_bytes() + b"edited")
    assert find_starts(env.context, MODEL) == []
    path.unlink()
    assert find_starts(env.context, MODEL) == []


def test_a_refusal_is_not_kept(env, monkeypatch):  # noqa: F811
    from src.app.phone_control.plan import ActionRefused

    _picture(env, "job-one")
    real = learning_source.test_source

    def refuse(*_args: Any) -> Any:
        raise ActionRefused("provenance_unverified")

    monkeypatch.setattr(learning_source, "test_source", refuse)
    assert find_starts(env.context, MODEL) == []
    monkeypatch.setattr(learning_source, "test_source", real)
    assert len(find_starts(env.context, MODEL)) == 1


# -- learned: the rating sittings -----------------------------------------------------------------------------------


@pytest.fixture
def loop_env(tmp_path, monkeypatch):
    environment = LoopEnv(tmp_path, monkeypatch)
    environment.pair()
    yield environment
    environment.close()


def _write(path: Path, text: str, second: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    os.utime(path, (1_800_000_000 + second, 1_800_000_000 + second))


def test_a_sitting_saved_again_builds_nothing_and_a_changed_one_derives_no_evidence(
    loop_env, monkeypatch
):
    loop_env.observed()
    folder = learning.rating_folder(loop_env.context)
    state = folder / "state" / "sitting-1.json"
    _write(state, '{"status": "open"}', 1)
    derived = _counted(monkeypatch, LearningLoop, "_digest")
    source = learned.LearnedSectionSource(loop_env.context, learned.HANDLER, open_work=True)
    built = _counted(monkeypatch, source, "_section")
    [first] = source()
    assert (len(derived), len(built)) == (1, 1)

    _write(state, '{"status": "open"}', 601)  # the sync worker's ten-minute save
    [again] = source()
    assert again is first
    assert (len(derived), len(built)) == (1, 1)

    _write(state, '{"status": "done"}', 602)
    source()
    assert (len(derived), len(built)) == (1, 2)


def test_a_state_file_is_read_only_when_it_was_written(tmp_path, monkeypatch):
    state = tmp_path / "state" / "sitting-1.json"
    _write(state, "one", 1)
    read = _counted(monkeypatch, Path, "read_bytes")
    marks = SittingMarks()
    first = marks.read(tmp_path)
    assert marks.read(tmp_path) == first
    assert len(read) == 1

    _write(state, "one", 2)
    assert marks.read(tmp_path) == first
    _write(state, "two", 3)
    assert marks.read(tmp_path) != first
    assert len(read) == 3

    before = marks.read(tmp_path)
    _write(tmp_path / "sitting-1.json", "{}", 1)
    assert marks.read(tmp_path) != before
    assert marks.read(None) == []


# -- learned: the open experiments ----------------------------------------------------------------------------------


def _unfinished(store: LearningExperimentStore, identity: str) -> None:
    data = make_payload("ordinary", [5, 6], per=0, experiment_id=identity)
    for number, variant in enumerate(data["plan"]):
        variant.update(status="queued", job_id=f"{identity}-{number}", image_refs=[])
    store.save_session(display_name=identity, payload=data, experiment_id=identity)


def test_history_is_asked_once_for_all_open_experiments_and_never_for_a_closed_one(tmp_path):
    store, records = LearningExperimentStore(tmp_path / "experiments"), tmp_path / "records.jsonl"
    _unfinished(store, "gone")
    _unfinished(store, "live")
    _unfinished(store, "closed")
    nothing = work.item_of(store, records, "closed", lambda _ids: {})
    assert nothing is not None
    done = work.abandon_one(store, records, "closed", nothing.revision, lookup=lambda _ids: {})
    assert done == "closed"
    assert eo.closure_of(store.load_session("closed"))
    asked: list[list[str]] = []
    statuses = {"live-0": "queued"}

    def lookup(job_ids):
        asked.append(sorted(job_ids))
        return dict(statuses)

    items = {item.experiment_id: item for item in work.survey(store, records, lookup).items}
    assert asked == [["gone-0", "gone-1", "live-0", "live-1"]]
    assert {name: item.state for name, item in items.items()} == {
        "gone": work.STATE_FINISHED,
        "live": work.STATE_RUNNING,
    }
    for name, item in items.items():  # as each one says when it is asked about alone
        assert work.item_of(store, records, name, lookup) == item

    statuses.clear()  # its job ended: the next survey says so
    [ended] = [i for i in work.survey(store, records, lookup).items if i.experiment_id == "live"]
    assert ended.state == work.STATE_FINISHED


def test_without_history_nothing_is_said_about_an_unfinished_plan():
    assert abandon.asked_once(None, []) is None
    plan = {"plan": [{"job_id": "a", "status": "queued"}]}
    unread = abandon.asked_once(lambda _ids: None, [plan])
    assert abandon.reconcile_payload(plan, unread) == plan
