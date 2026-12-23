"""MATRIX-M3: runner (batches into a fake inbox), state log, read-back from a fake database, report.  Hermetic."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from tools.matrix import intent as intent_mod
from tools.matrix import readback, report, runner
from tools.matrix import state as st
from tools.matrix.cli import main as cli_main
from tools.matrix.intent import pattern_png
from tools.matrix.probe import CellResult
from tools.matrix.writer import FEATURES_FILE, TIMINGS_FILE, ForeignFileError

pytestmark = pytest.mark.tool_nightly

DIGEST = "c" * 64
RECIPES = {"sdxl": runner.Recipe("sdxl-base", 3), "flux1": runner.Recipe("flux-base", 1)}


def _intent(cell: str, **over: Any) -> dict[str, Any]:
    base = {
        "cell": cell,
        "mode": "txt2img",
        "model": "m.safetensors",
        "prompt": "a still life",
        "negative_prompt": "",
        "seed": 1234,
        "width": 512,
        "height": 512,
        "lora": None,
        "hires": None,
        "adetailer": None,
        "upscale": None,
        "img2img": None,
    }
    base.update(over)
    return base


def _entry(cell: str, order: int, compiled: Any = "auto", **intent_over: Any) -> dict[str, Any]:
    family, feature = cell.split(".")
    if compiled == "auto":
        compiled = {"intent": _intent(cell, **intent_over), "job": {}, "product_changed": []}
    entry = {"order": order, "cell": cell, "family": family, "feature": feature, "workflow_id": ""}
    if compiled is not None:
        entry["compiled"] = compiled
    return entry


def _plan(*entries: dict[str, Any]) -> dict[str, Any]:
    return {
        "digest": DIGEST,
        "main_sha": "b" * 40,
        "spec_versions": {},
        "counts": {},
        "cells": list(entries),
    }


PROBES = {
    "sdxl.txt2img": {"checks": ["output_exists"], "ledger_ids": ["IMG-Q1.sdxl-family"]},
    "sdxl.negative_prompt": {"checks": ["output_exists"], "ledger_ids": ["IMG-Q1.sdxl-family"]},
    "sdxl.hires": {"checks": ["output_exists"], "ledger_ids": []},
    "sdxl.img2img": {"checks": ["output_exists"], "ledger_ids": []},
    "sdxl.lora": {"checks": ["output_exists", "lora_recorded"], "ledger_ids": []},
    "flux1.txt2img": {"checks": ["output_exists"], "ledger_ids": []},
}


def _basic_plan() -> dict[str, Any]:
    return _plan(
        _entry("sdxl.txt2img", 1),
        _entry("sdxl.negative_prompt", 2, negative_prompt="blurry"),
        _entry("flux1.txt2img", 3),
    )


def _run(tmp_path: Path, plan=None, tier="settings", **kw: Any) -> runner.RunReport:
    plan = plan or _basic_plan()
    rows = runner.select_cells(plan, PROBES, tier, kw.pop("families", []))
    return runner.run_plan(
        run_dir=tmp_path / "run",
        plan=plan,
        probe_results=[],
        rows=rows,
        recipes=kw.pop("recipes", RECIPES),
        inbox_root=tmp_path / "inbox",
        source_dir=tmp_path / "src",
        **kw,
    )


def _incoming(tmp_path: Path) -> list[Path]:
    folder = tmp_path / "inbox" / "incoming"
    return sorted(folder.glob("*.batch.json")) if folder.is_dir() else []


# -- writing ----------------------------------------------------------------------------------------------------


def test_one_batch_per_family_and_tier_in_the_app_format(tmp_path):
    report_ = _run(tmp_path)
    assert [b["batch_id"] for b in report_.batches] == [
        "matrix-cccccccc-sdxl-settings",
        "matrix-cccccccc-flux1-settings",
    ]
    files = _incoming(tmp_path)
    assert len(files) == 2
    batch = json.loads(files[0].read_text(encoding="utf-8"))
    assert batch["created_by"] == "tools.matrix"
    assert batch["authorization"]["kind"] == "standing_idle_gpu"
    assert batch["plan_digest"] == "sha256:" + DIGEST
    kinds = {i["kind"] for b in files for i in json.loads(b.read_text(encoding="utf-8"))["intents"]}
    assert kinds == {"image_recipe"}


def test_writing_the_same_batch_twice_admits_nothing_twice(tmp_path):
    first = _run(tmp_path)
    again = _run(tmp_path)
    assert len(first.batches) == 2 and again.batches == []
    assert {s["why"] for s in again.skipped} == {"already written"}
    assert len(_incoming(tmp_path)) == 2
    # the state file is lost, the app has taken the first file: nothing is written a second time either
    (tmp_path / "run" / "state.jsonl").unlink()
    taken = tmp_path / "inbox" / "state"
    taken.mkdir()
    _incoming(tmp_path)[0].replace(taken / _incoming(tmp_path)[0].name)
    _run(tmp_path)
    assert len(_incoming(tmp_path)) == 1  # the one still waiting; the taken one was not re-sent
    assert len(list(taken.iterdir())) == 1


def test_a_simulated_crash_leaves_state_unknown_and_no_rerun(tmp_path):
    _run(tmp_path)
    state = st.StateFile(tmp_path / "run" / "state.jsonl")
    key = st.cell_key(DIGEST, "sdxl.txt2img", "settings")
    state.append(key, st.RUNNING, cell="sdxl.txt2img", tier="settings", job_id="j1", attempt=1)
    for retry in (False, True):
        out = _run(tmp_path, retry_missing=retry)
        assert out.batches == []
        assert [u["cell"] for u in out.unknown] == ["sdxl.txt2img"]
    assert state.unknown()[0]["key"] == key
    assert len(_incoming(tmp_path)) == 2
    state.release_unknown("owner checked: the job never finished")
    assert state.status(key) == st.FAILED
    again = _run(tmp_path, retry_missing=True)  # only now, and into a new batch (attempt 2)
    assert [b["batch_id"] for b in again.batches] == ["matrix-cccccccc-sdxl-settings-r2"]
    assert len(_incoming(tmp_path)) == 3


def test_dry_run_writes_nothing(tmp_path):
    out = _run(tmp_path, dry_run=True)
    assert len(out.batches) == 2
    assert not (tmp_path / "inbox").exists() and not (tmp_path / "run").exists()


def test_cells_the_inbox_cannot_express_go_to_the_app_closed_lane(tmp_path):
    plan = _plan(
        _entry("sdxl.hires", 1, hires={"hr_scale": 1.5}),
        _entry("sdxl.txt2img", 2),
        _entry(
            "flux1.txt2img",
            3,
            compiled={"intent": _intent("flux1.txt2img"), "refusal": "ValueError: no"},
        ),
    )
    out = _run(tmp_path, plan=plan, tier="full", recipes={"sdxl": RECIPES["sdxl"]})
    assert [b["cells"] for b in out.batches] == [["sdxl.txt2img"]]
    assert [a["cell"] for a in out.app_closed] == ["sdxl.hires"]
    assert "no hires stage" in out.app_closed[0]["why"]
    assert out.refused == [{"cell": "flux1.txt2img", "tier": "full", "why": "ValueError: no"}]
    lane = json.loads((tmp_path / "run" / "app_closed.json").read_text(encoding="utf-8"))
    assert [item["cell"] for item in lane] == ["sdxl.hires"]
    no_recipe = _run(tmp_path / "other", recipes={})
    assert {a["why"].split(" (")[0] for a in no_recipe.app_closed} == {
        "no recipe bound to this family"
    }
    assert no_recipe.batches == []


def test_a_gap_cell_is_written_once_its_recipe_is_bound(tmp_path):
    assert _run(tmp_path, recipes={}).batches == []
    out = _run(tmp_path)  # same run folder, now with the recipes
    assert len(out.batches) == 2 and out.app_closed == []
    assert _run(tmp_path).batches == []


def test_a_file_with_other_content_under_the_same_id_is_not_taken_for_this_batch(tmp_path):
    _run(tmp_path)
    (tmp_path / "run" / "state.jsonl").unlink()
    changed = {**RECIPES, "sdxl": runner.Recipe("sdxl-base", 4)}
    out = _run(tmp_path, recipes=changed)
    assert [b["family"] for b in out.batches] == ["flux1"]
    assert {r["cell"] for r in out.rejected} == {"sdxl.txt2img", "sdxl.negative_prompt"}
    latest = st.StateFile(tmp_path / "run" / "state.jsonl").latest()
    assert latest[st.cell_key(DIGEST, "sdxl.txt2img", "settings")]["status"] == st.PENDING


def test_capability_only_when_the_cells_share_one_ledger_row(tmp_path):
    out = _run(tmp_path)
    by_id = {b["batch_id"]: b for b in out.batches}
    assert by_id["matrix-cccccccc-sdxl-settings"]["capability"] == "IMG-Q1.sdxl-family"
    assert by_id["matrix-cccccccc-flux1-settings"]["capability"] is None
    sdxl = json.loads(
        (tmp_path / "inbox" / "incoming" / "matrix-cccccccc-sdxl-settings.batch.json").read_text(
            "utf-8"
        )
    )
    assert (
        sdxl["review"] == {"kind": "rating", "sitting": "scores"}
        and sdxl["capability"] == "IMG-Q1.sdxl-family"
    )
    flux = json.loads(
        (tmp_path / "inbox" / "incoming" / "matrix-cccccccc-flux1-settings.batch.json").read_text(
            "utf-8"
        )
    )
    assert flux["review"] == {"kind": "outputs"} and "capability" not in flux


def test_img2img_and_lora_intents(tmp_path):
    plan = _plan(
        _entry("sdxl.img2img", 1, mode="img2img", img2img={"denoise": 0.45}, negative_prompt="x"),
        _entry("sdxl.lora", 2, lora={"name": "pears.safetensors", "weight": 0.7}),
    )
    out = _run(tmp_path, plan=plan)
    batch = json.loads(_incoming(tmp_path)[0].read_text(encoding="utf-8"))
    img, lora = batch["intents"]
    assert Path(img["source"]).name.startswith("matrix_pattern_") and Path(img["source"]).is_file()
    assert lora["prompt"].endswith("<lora:pears:0.7>")
    assert out.batches[0]["cells"] == ["sdxl.img2img", "sdxl.lora"]


def test_the_apps_validator_refusal_is_kept_verbatim(tmp_path):
    plan = _plan(_entry("sdxl.txt2img", 1, prompt="x" * 4001))  # past the schema's prompt bound
    out = _run(tmp_path, plan=plan)
    assert (
        len(out.rejected) == 1
        and out.rejected[0]["cell"] == "sdxl.txt2img"
        and out.rejected[0]["why"]
    )
    state = st.StateFile(tmp_path / "run" / "state.jsonl").latest()
    (line,) = state.values()
    assert line["status"] == st.FAILED and line["error"] == out.rejected[0]["why"]
    assert _incoming(tmp_path) == []


def test_options_and_helpers():
    assert runner.parse_recipes(["sdxl=my recipe@2"]) == {"sdxl": runner.Recipe("my recipe", 2)}
    for bad in ("sdxl", "sdxl=a", "sdxl=a/b@1"):
        with pytest.raises(runner.RunError):
            runner.parse_recipes([bad])
    with pytest.raises(runner.RunError):
        runner.select_cells(_basic_plan(), PROBES, "nope", [])
    assert [r["cell"] for r in runner.select_cells(_basic_plan(), PROBES, "smoke", ["flux1"])] == [
        "flux1.txt2img"
    ]
    intent = _intent("sdxl.lora", lora={"name": "a.b.safetensors", "weight": 0.7})
    assert runner.lora_prompt(intent) == intent_mod._prompt_text(intent)
    assert runner.hold_command(["x", "y"], timeout=5)[2:] == [
        "hold",
        "--caller",
        "matrix",
        "--timeout",
        "5",
        "--",
        "x",
        "y",
    ]
    seen: list[list[str]] = []
    assert runner.run_app_closed(["cmd"], launcher=lambda a: seen.append(a) or 0) == 0
    assert seen[0][-2:] == ["--", "cmd"] and "hold" in seen[0]
    with pytest.raises(runner.RunError):
        runner.run_app_closed([], launcher=lambda a: 0)


# -- read-back --------------------------------------------------------------------------------------------------


def _database(path: Path, rows: dict[str, tuple[str, Any, Any, str | None, Any]]) -> Path:
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE jobs (job_id TEXT, status TEXT, started_at TEXT, completed_at TEXT, error_message TEXT, result_json TEXT)"
    )
    for job_id, (status, started, completed, error, result) in rows.items():
        db.execute(
            "INSERT INTO jobs VALUES (?,?,?,?,?,?)",
            (
                job_id,
                status,
                started,
                completed,
                error,
                json.dumps(result) if result is not None else None,
            ),
        )
    db.commit()
    db.close()
    return path


def _result_for(path: Path | str) -> dict[str, Any]:
    return {
        "artifact": {"primary_path": str(path), "artifact_type": "image", "stage": "txt2img"},
        "metadata": {
            "resource_peaks": {"peak_vram_mib": 9000, "peak_ram_mib": 20000},
            "image_performance": {
                "schema": "stablenew.image-performance.v1",
                "stages": [{"stage": "txt2img"}],
            },
        },
    }


def _written(tmp_path: Path) -> dict[str, str]:
    _run(tmp_path)
    state = st.StateFile(tmp_path / "run" / "state.jsonl").latest()
    return {line["cell"]: line["job_id"] for line in state.values()}


def test_readback_settles_cells_from_a_copy_of_the_database(tmp_path):
    ids = _written(tmp_path)
    good = tmp_path / "good.png"
    good.write_bytes(pattern_png(64))
    db = _database(
        tmp_path / "jobs.sqlite3",
        {
            ids["sdxl.txt2img"]: (
                "completed",
                "2026-12-21T10:00:00",
                "2026-12-21T10:00:12.5",
                None,
                _result_for(good),
            ),
            ids["sdxl.negative_prompt"]: (
                "completed",
                "2026-12-21T10:00:12",
                "2026-12-21T10:00:20",
                None,
                _result_for(tmp_path / "gone.png"),
            ),
            ids["flux1.txt2img"]: ("failed", "a", "b", "CUDA out of memory", None),
        },
    )
    summary = readback.read_back(tmp_path / "run", db)
    assert summary["done"] == ["sdxl.txt2img", "sdxl.negative_prompt"] and summary["failed"] == [
        "flux1.txt2img"
    ]
    rows = {r["cell"]: r for r in readback.load_results(tmp_path / "run" / readback.RESULTS_FILE)}
    ok = rows["sdxl.txt2img"]
    assert ok["state"] == "ran_pass" and ok["duration_ms"] == 12500
    assert ok["peaks"] == {"peak_vram_mib": 9000, "peak_ram_mib": 20000}
    assert ok["image_performance"]["schema"] == "stablenew.image-performance.v1"
    assert ok["artifacts"][0]["path"] == str(good) and ok["job_ids"] == [ids["sdxl.txt2img"]]
    assert [c["state"] for c in ok["checks"]] == ["ran_pass"]
    assert rows["sdxl.negative_prompt"]["state"] == "ran_fail"
    assert (
        rows["flux1.txt2img"]["state"] == "failed"
        and rows["flux1.txt2img"]["error"] == "CUDA out of memory"
    )
    assert "validated" not in json.dumps(list(rows.values()))
    assert not (tmp_path / "run" / "scratch").exists()
    again = readback.read_back(tmp_path / "run", db)  # settled cells are not read twice
    assert again == {"done": [], "failed": [], "running": [], "waiting": [], "why": {}}
    assert len(readback.load_results(tmp_path / "run" / readback.RESULTS_FILE)) == 3


def test_readback_marks_running_and_leaves_unadmitted_jobs_waiting(tmp_path):
    ids = _written(tmp_path)
    db = _database(
        tmp_path / "jobs.sqlite3", {ids["sdxl.txt2img"]: ("running", "a", None, None, None)}
    )
    summary = readback.read_back(tmp_path / "run", db)
    assert summary["running"] == ["sdxl.txt2img"] and len(summary["waiting"]) == 2
    state = st.StateFile(tmp_path / "run" / "state.jsonl")
    assert [u["cell"] for u in state.unknown()] == ["sdxl.txt2img"]
    assert _run(tmp_path, retry_missing=True).batches == []  # running at "a crash" is not run again


def test_a_failed_cell_runs_again_only_on_request_into_a_new_batch(tmp_path):
    ids = _written(tmp_path)
    db = _database(
        tmp_path / "jobs.sqlite3", {ids["flux1.txt2img"]: ("failed", "a", "b", "boom", None)}
    )
    readback.read_back(tmp_path / "run", db)
    assert _run(tmp_path).batches == []
    retried = _run(tmp_path, retry_missing=True)
    assert [b["batch_id"] for b in retried.batches] == ["matrix-cccccccc-flux1-settings-r2"]
    assert len(_incoming(tmp_path)) == 3


# -- report -----------------------------------------------------------------------------------------------------


def _fixture_run(tmp_path: Path) -> Path:
    run = tmp_path / "run"
    run.mkdir()
    (run / "plan.json").write_text(
        json.dumps({"digest": DIGEST, "main_sha": "b" * 40}), encoding="utf-8"
    )
    probes = [
        CellResult("sdxl.txt2img", "sdxl", "txt2img", "runnable", "").to_dict(),
        CellResult("sdxl.hires", "sdxl", "hires", "runnable", "").to_dict(),
        CellResult("flux1.txt2img", "flux1", "txt2img", "missing", "no checkpoint").to_dict(),
    ]
    (run / "probe_results.json").write_text(json.dumps(probes), encoding="utf-8")
    lines = [
        {"cell": "sdxl.txt2img", "tier": "smoke", "state": "ran_fail", "duration_ms": 1},
        {
            "cell": "sdxl.txt2img",
            "tier": "smoke",
            "state": "ran_pass",
            "duration_ms": 9000,
            "peaks": {"peak_vram_mib": 1},
            "batch_id": "b1",
        },
        {"cell": "sdxl.hires", "tier": "full", "state": "failed", "error": "boom"},
    ]
    (run / "results.jsonl").write_text(
        "\n".join(json.dumps(x) for x in lines) + "\n{torn", encoding="utf-8"
    )
    return run


def test_report_regenerates_the_catalogue_files_from_fixtures(tmp_path):
    out = tmp_path / "data"
    features, timings, count = report.regenerate(_fixture_run(tmp_path), out)
    assert count == 2 and features.name == FEATURES_FILE and timings.name == TIMINGS_FILE
    cells = {c["cell"]: c for c in json.loads(features.read_text(encoding="utf-8"))["cells"]}
    assert (
        cells["sdxl.txt2img"]["check_state"] == "ran_pass"
        and cells["sdxl.txt2img"]["validated"] is False
    )
    assert (
        cells["sdxl.hires"]["check_state"] is None
        and cells["sdxl.hires"]["last_run"]["error"] == "boom"
    )
    assert "last_run" not in cells["flux1.txt2img"]
    runs = json.loads(timings.read_text(encoding="utf-8"))["runs"]
    assert runs["sdxl.txt2img"]["duration_ms"] == 9000 and runs["sdxl.txt2img"]["peaks"] == {
        "peak_vram_mib": 1
    }
    assert "validated" not in json.dumps(runs)
    report.regenerate(tmp_path / "run", out)  # idempotent
    assert json.loads(timings.read_text(encoding="utf-8"))["runs"] == runs


def test_report_never_overwrites_a_foreign_file(tmp_path):
    out = tmp_path / "data"
    out.mkdir()
    (out / FEATURES_FILE).write_text(json.dumps({"schema": "catalogue.features"}), encoding="utf-8")
    with pytest.raises(ForeignFileError):
        report.regenerate(_fixture_run(tmp_path), out)
    assert not (out / TIMINGS_FILE).exists()


def test_cli_release_and_report(tmp_path, capsys):
    run = _fixture_run(tmp_path)
    st.StateFile(run / "state.jsonl").append("k", st.RUNNING, cell="c", tier="smoke")
    assert cli_main(["release", "--run-dir", str(run)]) == 2  # a note is needed
    assert cli_main(["release", "--run-dir", str(run), "--release-note", "checked"]) == 0
    assert st.StateFile(run / "state.jsonl").status("k") == st.FAILED
    assert cli_main(["report", "--run-dir", str(run), "--out", str(tmp_path / "data")]) == 0
    assert "2 cells carry a run" in capsys.readouterr().out
    assert cli_main(["readback", "--run-dir", str(run)]) == 2


def test_the_state_log_tolerates_a_torn_line_and_refuses_unknown_words(tmp_path):
    state = st.StateFile(tmp_path / "s.jsonl")
    state.append("k", st.WRITTEN)
    with state.path.open("a", encoding="utf-8") as handle:
        handle.write('{"key": "k", "sta')
    assert state.status("k") == st.WRITTEN
    with pytest.raises(st.StateError):
        state.append("k", "validated")
