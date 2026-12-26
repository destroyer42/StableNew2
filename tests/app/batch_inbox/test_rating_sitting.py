"""IG-5: the To Rate sitting a finished inbox batch registers, and the service hook that calls it."""
# ruff: noqa: F811 (imported fixtures are used as arguments)

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.app.batch_inbox import parse_batch_bytes
from src.app.batch_inbox.rating_sitting import (
    ANSWER_FOLDER,
    BatchRatingSittings,
    one_line,
    task_id_for,
)
from src.video.video_eval_rating_task import load_rating_specs
from tests.app.batch_inbox.test_service import (  # noqa: F401 - the fixtures are the module's own
    BATCH_ID,
    FakePlanner,
    hand_over,
    jobs,
    service,
    store,
)


def batch_of(inbox, *, review=None, **changes):
    changes = dict(changes)
    if review is not None:
        changes["review"] = review
    return parse_batch_bytes(inbox.encode(inbox.batch(**changes)), source_roots=[inbox.root])


@pytest.fixture
def clips(tmp_path: Path) -> dict[str, str]:
    """Four jobs with one output file each, and a job without any."""

    found: dict[str, str] = {}
    for name in ("j1", "j2", "j3", "j4"):
        path = tmp_path / "outputs" / f"{name}.mp4"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(f"clip {name}".encode())  # clips with the same bytes are left out
        found[name] = str(path)
    return found


def sittings(tmp_path: Path, clips: dict[str, str]) -> BatchRatingSittings:
    return BatchRatingSittings(
        tmp_path / "rating_tasks", lambda job_id: [clips[job_id]] if job_id in clips else []
    )


def registered(tmp_path: Path):
    (entry,) = load_rating_specs(tmp_path / "rating_tasks")
    path, spec, error = entry
    assert spec is not None and error == "", error
    return json.loads(path.read_text(encoding="utf-8")), spec


def test_a_pairs_batch_registers_one_sitting_with_the_reason_line(inbox, tmp_path, clips):
    task_id = sittings(tmp_path, clips)(batch_of(inbox), ("j1", "j2", "j3", "j4"))

    data, spec = registered(tmp_path)
    assert task_id == data["task_id"] == task_id_for(BATCH_ID)
    assert data["title"] == "LIM-VIDEO re-run"
    assert data["kind"] == "pairs"
    assert data["instructions"].startswith("Why: limit test, Animate 1.3.0 at 121 frames. ")
    assert [item["item_id"] for item in data["items"]] == ["p01", "p02"]
    assert [clip["clip_id"] for clip in data["items"][0]["clips"]] == ["A", "B"]
    assert data["items"][1]["clips"][0]["path"] == clips["j3"]
    assert data["result"]["adapter"] == "answer_file"
    assert data["result"]["path"].endswith(f"{ANSWER_FOLDER}\\{task_id}.answers.json") or data[
        "result"
    ]["path"].endswith(f"{ANSWER_FOLDER}/{task_id}.answers.json")
    assert spec.task_id == task_id


def test_an_odd_last_output_is_left_out_of_the_pairs(inbox, tmp_path, clips):
    sittings(tmp_path, clips)(batch_of(inbox), ("j1", "j2", "j3"))

    data, _spec = registered(tmp_path)
    assert [item["item_id"] for item in data["items"]] == ["p01"]


def test_a_scores_batch_has_one_clip_an_item_and_an_overall_score(inbox, tmp_path, clips):
    batch = batch_of(inbox, review={"kind": "rating", "sitting": "scores"})

    sittings(tmp_path, clips)(batch, ("j1", "j2", "missing"))

    data, _spec = registered(tmp_path)
    assert data["kind"] == "scores"
    assert [item["item_id"] for item in data["items"]] == ["o01", "o02"]
    assert (
        data["criteria"][0]["criterion_id"] == "overall" and data["criteria"][0]["type"] == "score"
    )
    assert "Score each one" in data["instructions"]


def test_a_batch_that_asks_for_outputs_only_registers_nothing(inbox, tmp_path, clips):
    batch = batch_of(inbox, review={"kind": "outputs"})

    assert sittings(tmp_path, clips)(batch, ("j1", "j2")) is None
    assert not (tmp_path / "rating_tasks").exists()


def test_no_outputs_or_no_folder_registers_nothing(inbox, tmp_path, clips):
    assert sittings(tmp_path, clips)(batch_of(inbox), ("missing",)) is None
    nowhere = BatchRatingSittings(lambda: None, lambda job_id: [clips["j1"]])
    assert nowhere(batch_of(inbox), ("j1", "j2")) is None


def test_finishing_again_later_registers_once(inbox, tmp_path, clips):
    """A restart can finish the same batch again, at another time; the first sitting stands."""

    start = datetime(2026, 12, 11, 12, 0, tzinfo=UTC)
    times = iter([start, start + timedelta(minutes=5)])
    sitting = BatchRatingSittings(
        tmp_path / "rating_tasks", lambda job_id: [clips[job_id]], clock=lambda: next(times)
    )

    first = sitting(batch_of(inbox), ("j1", "j2"))
    again = sitting(batch_of(inbox), ("j1", "j2"))

    assert first == again == task_id_for(BATCH_ID)
    data, _spec = registered(tmp_path)
    assert data["created_at"] == start.isoformat(timespec="seconds")


def test_finishing_again_with_other_clips_leaves_the_first_sitting(inbox, tmp_path, clips):
    sitting = sittings(tmp_path, clips)

    assert sitting(batch_of(inbox), ("j1", "j2")) == task_id_for(BATCH_ID)
    assert sitting(batch_of(inbox), ("j3", "j4")) is None

    data, _spec = registered(tmp_path)
    assert [clip["path"] for clip in data["items"][0]["clips"]] == [clips["j1"], clips["j2"]]


def test_a_reader_that_fails_leaves_that_clip_out(inbox, tmp_path, clips):
    def outputs(job_id):
        if job_id == "j2":
            raise OSError("gone")
        return [clips[job_id]]

    BatchRatingSittings(tmp_path / "rating_tasks", outputs)(
        batch_of(inbox), ("j1", "j2", "j3", "j4")
    )

    data, _spec = registered(tmp_path)
    assert [clip["path"] for item in data["items"] for clip in item["clips"]] == [
        clips["j1"],
        clips["j3"],
    ]


def test_a_reason_with_a_pc_path_is_not_sent_to_the_phone(inbox, tmp_path, clips):
    batch = batch_of(inbox, reason="limit test of C:\\Users\\rob\\x\\y.png at 121 frames")

    sittings(tmp_path, clips)(batch, ("j1", "j2"))

    data, _spec = registered(tmp_path)
    assert "C:" not in data["instructions"] and "\\" not in data["instructions"]


def test_the_helpers_make_one_line_and_distinct_ids():
    assert one_line("a\n  b\tc", 10) == "a b c"
    assert one_line("x" * 50, 5) == "xxxxx"
    assert one_line("\\\\server\\share", 40) == ""
    ids = {task_id_for(name) for name in ("a.b", "a-b", "a_b", "x" * 64)}
    assert len(ids) == 4 and all(2 < len(i) <= 64 for i in ids)


# -- the service hook ------------------------------------------------------------------------------------------------


def test_the_service_calls_the_hook_before_the_batch_moves_to_done(store, jobs, inbox):
    seen: list[tuple[str, tuple[str, ...], bool]] = []

    def on_done(batch, job_ids):
        seen.append((batch.batch_id, tuple(job_ids), store.record(batch.batch_id).status != "done"))

    hand_over(store, inbox.encode(inbox.batch()))
    svc = service(store, jobs, inbox, FakePlanner(count=2), on_done=on_done)
    svc.tick()
    jobs.history_store.finish()
    svc.tick()

    assert len(seen) == 1
    batch_id, job_ids, still_open = seen[0]
    assert batch_id == BATCH_ID and len(job_ids) == 2 and still_open
    assert store.record(BATCH_ID).status == "done"
    svc.tick()
    assert len(seen) == 1


def test_a_hook_that_raises_never_keeps_a_batch_from_finishing(store, jobs, inbox):
    def on_done(_batch, _job_ids):
        raise RuntimeError("no sitting today")

    hand_over(store, inbox.encode(inbox.batch()))
    svc = service(store, jobs, inbox, FakePlanner(count=1), on_done=on_done)
    svc.tick()
    jobs.history_store.finish()
    svc.tick()

    assert store.record(BATCH_ID).status == "done"
