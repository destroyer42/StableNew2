"""LEARN-LOOP LOOP-5a: the bulk close of finished, never-rated experiments (hermetic; pure rules over a temp store).

The plan is read-only; applying needs the plan's own id and writes only each session's ``closure`` block.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from src.learning import experiment_outcome as eo
from src.learning import phone_experiment as phone
from src.learning.experiment_store import LearningExperimentStore
from tests.learning_v2.test_experiment_outcome_870 import payload

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
OLD = (NOW - timedelta(days=30)).isoformat()
FRESH = (NOW - timedelta(days=1)).isoformat()


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): sha(p) for p in sorted(root.rglob("*")) if p.is_file()}


def stamp(store: LearningExperimentStore, experiment_id: str, when: str) -> None:
    """The session's last-saved date, as the store's index records it."""

    index = json.loads((store.root / "index.json").read_text(encoding="utf-8"))
    index["entries"][experiment_id]["updated_at"] = when
    (store.root / "index.json").write_text(json.dumps(index), encoding="utf-8")


def add(store, experiment_id, study="lora_composition", when=OLD, **kw):
    data = payload(study, ["A", "B", "C"], experiment_id=experiment_id, **kw)
    data["current_experiment"]["metadata"]["qualification_batch"] = {"admission": "confirmed"}
    store.save_session(display_name=experiment_id, payload=data, experiment_id=experiment_id)
    stamp(store, experiment_id, when)
    return data


def rows(experiment_id, refs, score=4):
    return [
        {
            "metadata": {
                "record_kind": "learning_experiment_rating",
                "experiment_id": experiment_id,
                "job_id": "job-0",
                "image_path": ref,
                "user_rating": score,
                "user_rating_raw": score,
            }
        }
        for ref in refs
    ]


def write_records(tmp_path, found=()):
    path = tmp_path / "learning_records.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in found), encoding="utf-8")
    return path


@pytest.fixture
def store(tmp_path):
    return LearningExperimentStore(tmp_path / "experiments")


def plan(store, records, **kw):
    return {e.experiment_id: e for e in phone.bulk_close_plan(store, records, now=NOW, **kw)}


def test_the_plan_closes_only_old_finished_unrated_ordinary_or_local_experiments(tmp_path, store):
    add(store, "stale-lora")
    add(store, "stale-ordinary", study="ordinary")
    add(store, "fresh", when=FRESH)
    add(store, "running", status="running")
    add(store, "matrix", study="model_comparison")
    add(store, "strength", study="fix_strength")
    rated = add(store, "rated", study="prompt_slot")
    refs = [ref for item in rated["plan"] for ref in item["image_refs"]]
    closed = add(store, "closed", study="prompt_slot")
    assert store.set_closure("closed", eo.build_closure(closed, {}, now=NOW))
    records = write_records(tmp_path, rows("rated", refs))

    found = plan(store, records)

    would = {key for key, entry in found.items() if entry.close}
    assert would == {"stale-lora", "stale-ordinary"}
    assert "newer than" in found["fresh"].reason
    assert (
        found["running"].reason
        == "Generation has not finished. Close the experiment after every variant has completed, failed or been cancelled."
    )
    assert found["matrix"].reason == found["strength"].reason == "study judged by its own review"
    assert found["rated"].reason.startswith("outcome is ")
    assert found["closed"].reason == "closed"
    # Zero days means every stale-or-fresh finished one.
    assert {k for k, e in plan(store, records, older_than_days=0).items() if e.close} == {
        "stale-lora",
        "stale-ordinary",
        "fresh",
    }


def test_planning_writes_nothing(tmp_path, store):
    add(store, "stale-lora")
    records = write_records(tmp_path)
    before = tree(tmp_path)

    entries = phone.bulk_close_plan(store, records, now=NOW)

    assert [e.close for e in entries] == [True]
    assert tree(tmp_path) == before


def test_applying_needs_the_plan_id_and_writes_only_the_closure_blocks(tmp_path, store):
    first = add(store, "stale-a")
    originals = {"stale-a": first}
    add(store, "stale-b", study="ordinary")
    add(store, "fresh", when=FRESH)
    records = write_records(tmp_path)
    entries = phone.bulk_close_plan(store, records, now=NOW)
    with pytest.raises(phone.BulkCloseRefused):
        phone.apply_bulk_close(store, records, entries, "0" * 16, now=NOW)
    assert all(eo.closure_of(store.load_session(e.experiment_id)) is None for e in entries)
    before = tree(tmp_path)
    index_before = (store.root / "index.json").read_bytes()

    result = phone.apply_bulk_close(store, records, entries, phone.plan_id(entries), now=NOW)

    assert set(result.closed) == {"stale-a", "stale-b"} and result.skipped == ()
    changed = {name for name, digest in tree(tmp_path).items() if before.get(name) != digest}
    assert changed == {"experiments/stale-a/session.json", "experiments/stale-b/session.json"}
    assert (store.root / "index.json").read_bytes() == index_before
    for experiment_id in result.closed:
        saved = store.load_session(experiment_id)
        block = eo.closure_of(saved)
        assert block is not None and block["note"] == phone.CLOSE_NOTE
        assert block["outcome_code"] == eo.OUTCOME_INSUFFICIENT_EVIDENCE
        # Nothing but the block differs from what was saved.
        without = {k: v for k, v in saved.items() if k != "closure"}
        if experiment_id in originals:
            assert without == originals[experiment_id]
    assert eo.closure_of(store.load_session("fresh")) is None
    # Reopen is the undo, and the derived outcome says "closed by operator".
    assert eo.reopen_experiment(store, "stale-a") is True
    assert eo.closure_of(store.load_session("stale-a")) is None


def test_an_experiment_rated_since_the_plan_is_not_closed(tmp_path, store):
    data = add(store, "stale-a")
    add(store, "stale-b")
    records = write_records(tmp_path)
    entries = phone.bulk_close_plan(store, records, now=NOW)
    identity = phone.plan_id(entries)
    # Rated after the dry run: the same plan id is refused (the evidence digest changed).
    refs = [ref for item in data["plan"] for ref in item["image_refs"]]
    write_records(tmp_path, rows("stale-a", refs[:1]))
    fresh = phone.bulk_close_plan(store, records, now=NOW)
    assert phone.plan_id(fresh) != identity
    with pytest.raises(phone.BulkCloseRefused):
        phone.apply_bulk_close(store, records, fresh, identity, now=NOW)
    # And a plan that was shown, then something rated before its own apply, skips only that one.
    result = phone.apply_bulk_close(store, records, entries, identity, now=NOW)
    assert result.closed == ("stale-b",)
    assert result.skipped == (("stale-a", "changed since the plan"),)
    assert eo.closure_of(store.load_session("stale-a")) is None


def test_a_session_the_pc_cannot_read_is_listed_and_never_closed(tmp_path, store):
    store.save_session(
        display_name="odd",
        payload={"current_experiment": {"experiment_id": "odd", "name": "odd"}, "plan": []},
        experiment_id="odd",
    )
    stamp(store, "odd", OLD)

    [entry] = phone.bulk_close_plan(store, write_records(tmp_path), now=NOW)

    assert entry.close is False and entry.reason


def test_the_tool_prints_a_dry_run_and_applies_only_with_the_plan_id(tmp_path, store, capsys):
    from tools import learning_close_finished as tool

    add(store, "stale-a")
    records = write_records(tmp_path)
    base = ["--root", str(store.root), "--records", str(records)]
    before = tree(tmp_path)

    assert tool.main(base) == 0
    shown = capsys.readouterr().out
    assert "stale-a" in shown and "Dry run" in shown
    identity = phone.plan_id(phone.bulk_close_plan(store, records))
    assert identity in shown
    assert tree(tmp_path) == before  # the default writes nothing

    assert tool.main([*base, "--apply"]) == 2  # no plan id: refused
    assert eo.closure_of(store.load_session("stale-a")) is None
    assert tool.main([*base, "--apply", "--plan-id", "0" * 16]) == 2
    assert eo.closure_of(store.load_session("stale-a")) is None
    assert tool.main([*base, "--apply", "--plan-id", identity]) == 0
    assert eo.closure_of(store.load_session("stale-a")) is not None


def test_the_tool_refuses_a_store_that_does_not_exist(tmp_path, capsys):
    from tools import learning_close_finished as tool

    missing = tmp_path / "nowhere"

    assert tool.main(["--root", str(missing), "--records", str(tmp_path / "r.jsonl")]) == 2
    assert not missing.exists()  # it did not even create the folder
