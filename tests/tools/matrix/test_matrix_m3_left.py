"""MATRIX-M3-LEFT: a refused batch is shown failed with its reason, and a damaged run file is never overwritten."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.app.batch_inbox.pickup import InboxPickup
from src.app.batch_inbox.reasons import BatchRejected, RejectReason
from src.app.batch_inbox.store import InboxStore
from tests.tools.matrix.test_matrix_m3 import (
    DIGEST,
    _basic_plan,
    _database,
    _fixture_run,
    _incoming,
    _run,
    _written,
)
from tools.matrix import jsonl, readback, report, runner
from tools.matrix import state as st
from tools.matrix.cli import main as cli_main

pytestmark = pytest.mark.tool_nightly

SDXL = "matrix-cccccccc-sdxl-settings"
SDXL_CELLS = ["sdxl.txt2img", "sdxl.negative_prompt"]


def _app_takes(tmp_path: Path) -> InboxStore:
    """The app's own pick-up and store, on the fake inbox."""

    store = InboxStore(tmp_path / "inbox")
    pickup = InboxPickup(store, source_roots=(tmp_path / "src",))
    for _ in range(3):  # a pick-up may first wait for a file to settle
        pickup.scan()
    return store


def _state(tmp_path: Path) -> dict[str, dict]:
    lines = st.StateFile(tmp_path / "run" / "state.jsonl").latest().values()
    return {line["cell"]: line for line in lines}


def _refuse(store: InboxStore) -> None:
    store.reject_accepted(
        SDXL, BatchRejected(RejectReason.MODEL_MISSING, "needs m.safetensors", intent_index=0)
    )


# -- refused batches ------------------------------------------------------------------------------------------------


def test_a_batch_refused_while_planning_fails_its_cells_with_the_reason(tmp_path):
    _written(tmp_path)
    store = _app_takes(tmp_path)
    db = _database(tmp_path / "jobs.sqlite3", {})
    before = readback.read_back(tmp_path / "run", db)
    assert len(before["waiting"]) == 3 and before["why"] == {}

    _refuse(store)
    summary = readback.read_back(tmp_path / "run", db)
    assert summary["failed"] == SDXL_CELLS and summary["waiting"] == ["flux1.txt2img"]
    why = summary["why"]["sdxl.txt2img"]
    assert "model_missing" in why and "needs m.safetensors" in why
    assert _state(tmp_path)["sdxl.txt2img"]["error"] == why
    rows = {r["cell"]: r for r in readback.load_results(tmp_path / "run" / readback.RESULTS_FILE)}
    assert rows["sdxl.txt2img"]["state"] == "failed" and rows["sdxl.txt2img"]["error"] == why

    assert _run(tmp_path).batches == []  # not on its own
    again = _run(tmp_path, retry_missing=True)
    assert [b["batch_id"] for b in again.batches] == [SDXL + "-r2"]
    # the refusal of the first attempt is not taken for the second one's
    assert set(SDXL_CELLS) <= set(readback.read_back(tmp_path / "run", db)["waiting"])


def test_a_batch_refused_at_pick_up_fails_its_cells(tmp_path):
    _written(tmp_path)
    store = InboxStore(tmp_path / "inbox")
    source = tmp_path / "inbox" / "incoming" / f"{SDXL}.batch.json"
    store.reject(source, SDXL, BatchRejected(RejectReason.BATCH_CONFLICT, "same id"))
    summary = readback.read_back(tmp_path / "run", _database(tmp_path / "jobs.sqlite3", {}))
    assert summary["failed"] == SDXL_CELLS and "same id" in summary["why"]["sdxl.txt2img"]


def test_another_files_refusal_under_the_same_id_is_not_ours(tmp_path):
    _written(tmp_path)
    source = tmp_path / "inbox" / "incoming" / f"{SDXL}.batch.json"
    changed = {**json.loads(source.read_text(encoding="utf-8")), "label": "someone else's"}
    source.write_text(json.dumps(changed), encoding="utf-8")
    InboxStore(tmp_path / "inbox").reject(
        source, SDXL, BatchRejected(RejectReason.BATCH_CONFLICT, "same id")
    )
    summary = readback.read_back(tmp_path / "run", _database(tmp_path / "jobs.sqlite3", {}))
    assert summary["failed"] == [] and len(summary["waiting"]) == 3


def test_a_held_batch_says_why_it_waits_and_a_cancelled_one_fails(tmp_path):
    ids = _written(tmp_path)
    store = _app_takes(tmp_path)
    # one job was admitted before the cancel: it settles by its own row, only the other cell fails
    db = _database(
        tmp_path / "jobs.sqlite3", {ids["sdxl.txt2img"]: ("running", "a", None, None, None)}
    )
    store.needs_ok("matrix-cccccccc-flux1-settings", ["long_job"])
    store.cancel(SDXL)
    summary = readback.read_back(tmp_path / "run", db)
    assert summary["running"] == ["sdxl.txt2img"] and summary["failed"] == ["sdxl.negative_prompt"]
    assert summary["waiting"] == ["flux1.txt2img"]
    assert "long_job" in summary["why"]["flux1.txt2img"]
    assert "cancelled" in summary["why"]["sdxl.negative_prompt"]


# -- damaged files --------------------------------------------------------------------------------------------------


def _damage(path: Path) -> bytes:
    data = path.read_bytes()
    path.write_bytes(
        data[: len(data) // 2] + b"\x00" + data[len(data) // 2 + 1 :]
    )  # a hole in the middle
    return path.read_bytes()


@pytest.mark.parametrize("name", ["state.jsonl", "cells.json", "plan.json"])
def test_a_damaged_run_file_stops_the_run_and_is_left_alone(tmp_path, name):
    _run(tmp_path, families=["sdxl"])
    run = tmp_path / "run"
    damaged = _damage(run / name)
    kept = {p.name: p.read_bytes() for p in run.iterdir() if p.is_file()}
    with pytest.raises(jsonl.DamagedFileError, match=name.replace(".", r"\.")):
        _run(tmp_path)
    assert (run / name).read_bytes() == damaged
    assert {p.name: p.read_bytes() for p in run.iterdir() if p.is_file()} == kept
    assert len(_incoming(tmp_path)) == 1  # nothing was handed over a second time


def test_damaged_results_stop_the_read_back_and_the_report(tmp_path, capsys):
    ids = _written(tmp_path)
    run = tmp_path / "run"
    good = json.dumps({"cell": "a.b", "tier": "smoke", "state": "ran_pass"})
    (run / "results.jsonl").write_text("{broken\n" + good + "\n", encoding="utf-8")
    before = (run / "results.jsonl").read_bytes(), (run / "state.jsonl").read_bytes()
    db = _database(
        tmp_path / "jobs.sqlite3", {ids["flux1.txt2img"]: ("failed", "a", "b", "boom", None)}
    )
    with pytest.raises(jsonl.DamagedFileError):
        readback.read_back(run, db)
    with pytest.raises(jsonl.DamagedFileError):
        report.regenerate(run, tmp_path / "data")
    assert cli_main(["readback", "--run-dir", str(run), "--jobs-db", str(db)]) == 2
    assert "results.jsonl is damaged (line 1" in capsys.readouterr().err
    assert ((run / "results.jsonl").read_bytes(), (run / "state.jsonl").read_bytes()) == before
    assert not (tmp_path / "data").exists()


def test_a_torn_last_line_does_not_swallow_the_next_record(tmp_path):
    state = st.StateFile(tmp_path / "s.jsonl")
    state.append("a", st.WRITTEN)
    with state.path.open("a", encoding="utf-8") as handle:
        handle.write('{"key": "b", "sta')
    state.append("c", st.DONE)
    state.append("d", st.FAILED)
    assert {k: v["status"] for k, v in state.latest().items()} == {
        "a": st.WRITTEN,
        "c": st.DONE,
        "d": st.FAILED,
    }
    assert '{"key": "b", "sta' in state.path.read_text(encoding="utf-8")  # history is kept
    # a whole last line that only lost its newline is a record, and stays one
    state.path.write_bytes(state.path.read_bytes().rstrip(b"\n"))
    state.append("e", st.DONE)
    assert set(state.latest()) == {"a", "c", "d", "e"}


def test_a_torn_results_line_is_still_readable_by_the_report(tmp_path):
    run = _fixture_run(tmp_path)  # its results end in a torn line
    readback.append_result(run / "results.jsonl", {"cell": "x.y", "tier": "smoke"})
    assert len(readback.load_results(run / "results.jsonl")) == 4


def test_the_folder_of_another_plan_is_refused(tmp_path):
    _run(tmp_path)
    other = {**_basic_plan(), "digest": "d" * 64}
    with pytest.raises(runner.RunError, match=DIGEST):
        _run(tmp_path, plan=other)
