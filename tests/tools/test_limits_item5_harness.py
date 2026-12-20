"""LIMITS-AUDIT item 5 re-baseline harness: the plan and its digest, the inbox batch, the read-back, the report and the guarded
direct runner.

Hermetic and GPU-free: the job repository is a throwaway SQLite file, the direct executor is a fake, the batch inbox is a
temporary folder, and nothing starts or contacts ComfyUI, Forge, the app or the network. No limit value is read for change.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.app.batch_inbox.reasons import BatchRejected
from src.app.batch_inbox.schema import SCHEMA
from src.app.batch_inbox.validator import parse_batch_bytes
from tools.diagnostics import limit_records
from tools.qualification.char_lib_cls1.run import Guards, RunRefused
from tools.qualification.limits_item5 import __main__ as cli
from tools.qualification.limits_item5 import direct as direct_mod
from tools.qualification.limits_item5 import inbox as inbox_mod
from tools.qualification.limits_item5 import plan as plan_mod
from tools.qualification.limits_item5 import report as report_mod
from tools.qualification.limits_item5 import results as results_mod

PLAN_DIGEST = "6a60f9f555a30e0284324090680f3b3d4ec1e07aa9d0873cbc46bc16255962fe"
RECIPES = {
    key: {"recipe": f"item5-{key}", "revision": 1}
    for key in ("ideogram4", "qwen20", "qwen21", "qwen21_turbo")
}
HOST = report_mod.Host(
    total_vram_mib=12282, total_ram_mib=48947, baseline_vram_mib=1000, baseline_ram_mib=6000
)


@pytest.fixture
def still(tmp_path: Path) -> Path:
    path = tmp_path / "pictures" / "still.png"
    path.parent.mkdir()
    Image.new("RGB", (64, 64), (90, 90, 90)).save(path)
    return path


@pytest.fixture
def bindings(still: Path) -> dict[str, Any]:
    return {"recipes": RECIPES, "sources": {"still": str(still)}}


@pytest.fixture
def plan(bindings: dict[str, Any]) -> dict[str, Any]:
    return plan_mod.load_plan(bindings=bindings)


# --- plan -------------------------------------------------------------------------------------------------------------


def test_plan_digest_is_pinned_and_covers_the_bindings(plan: dict[str, Any]) -> None:
    bare = plan_mod.load_plan()
    assert plan_mod.plan_digest(bare) == PLAN_DIGEST
    assert plan_mod.plan_digest(plan) != PLAN_DIGEST
    other = copy.deepcopy(RECIPES)
    other["qwen20"]["revision"] = 2
    assert plan_mod.plan_digest(plan_mod.load_plan(bindings={"recipes": other})) != PLAN_DIGEST


def test_routes_and_reasons(plan: dict[str, Any]) -> None:
    assert plan_mod.arms_of(plan, plan_mod.ROUTE_DIRECT) == (
        "LTX-CW",
        "PIN-A14B",
        "PIN-TI2V",
        "KEEPWARM-TI2V",
    )
    assert len(plan_mod.arms_of(plan, plan_mod.ROUTE_INBOX)) == 6
    for arm in plan_mod.arms_of(plan, plan_mod.ROUTE_DIRECT):
        assert plan["arms"][arm]["why_direct"]
    assert {r.label for r in plan_mod.runs_of(plan, "A14B-CW")} == {"A14B-CW/cold", "A14B-CW/warm"}


def test_second_runs_use_their_own_seed(plan: dict[str, Any]) -> None:
    # An identical graph in a ComfyUI that is still running is served from its cache, so its time is not a run.
    # Arms that repeat the cold seed on purpose; the arm's note must say why.
    deliberate: set[str] = {"PIN-TI2V"}  # the trial of TI2V-CW: same seeds, one change
    seeds = [
        r.seed
        for arm in plan_mod.arms_of(plan)
        if arm not in deliberate
        for r in plan_mod.runs_of(plan, arm)
    ]
    for arm in plan_mod.arms_of(plan):
        for run in plan_mod.runs_of(plan, arm):
            if run.role in {"warm", "cold_again"} and arm not in deliberate:
                assert seeds.count(run.seed) == 1, f"{run.label} repeats seed {run.seed}"


@pytest.mark.parametrize(
    "bad",
    [
        {"extra": 1},
        {"recipes": {"nope": {"recipe": "x", "revision": 1}}},
        {"recipes": {"qwen20": {"recipe": "x", "revision": 0}}},
    ],
)
def test_bad_bindings_are_refused(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        plan_mod.load_plan(bindings=bad)


def test_the_register_still_shows_the_recorded_limits(plan: dict[str, Any]) -> None:
    records, _ = limit_records.load_all()
    assert plan_mod.check_register(plan, records) == []


def test_register_drift_is_reported(plan: dict[str, Any]) -> None:
    class Fake:
        label = "surface:comfy_workflow_readiness@-/V34"
        limit = "needs 8 GB free"

    problems = plan_mod.check_register(plan, [Fake()])
    assert any("V34-ram" in p and "16 GB" in p for p in problems)
    assert any("no limit record" in p for p in problems)


# --- inbox ------------------------------------------------------------------------------------------------------------


def test_batch_holds_only_inbox_arms_and_passes_the_apps_validator(plan: dict[str, Any]) -> None:
    build = inbox_mod.build_batch(plan, "item5-test")
    assert build.skipped == {}
    assert [i["kind"] for i in build.batch["intents"]].count("video_workflow") == 4
    assert [i["kind"] for i in build.batch["intents"]].count("image_recipe") == 4
    workflows = {i.get("workflow") for i in build.batch["intents"]}
    assert not workflows & {"ltx25_distilled_i2v_v1"}
    assert build.batch["schema"] == SCHEMA
    assert build.batch["authorization"]["kind"] == "standing_idle_gpu"
    checked = inbox_mod.validate(build.batch)
    assert checked.batch_id == "item5-test"
    assert build.batch["plan_digest"] == "sha256:" + plan_mod.plan_digest(plan)


def test_unbound_arms_are_left_out_with_the_reason() -> None:
    build = inbox_mod.build_batch(plan_mod.load_plan(), "none")
    assert build.batch["intents"] == []
    assert set(build.skipped) == set(plan_mod.arms_of(plan_mod.load_plan(), "inbox"))


def test_ltx_intent_would_be_refused_by_the_validator(plan: dict[str, Any]) -> None:
    build = inbox_mod.build_batch(plan, "ltx-check")
    build.batch["intents"] = [
        {**build.batch["intents"][0], "workflow": "ltx25_distilled_i2v_v1", "version": "1.2.0"}
    ]
    with pytest.raises(BatchRejected):
        inbox_mod.validate(build.batch)


def test_write_is_atomic_and_job_ids_are_exact(plan: dict[str, Any], tmp_path: Path) -> None:
    incoming = tmp_path / "inbox" / "incoming"
    build = inbox_mod.build_batch(plan, "item5-write")
    checked = inbox_mod.write_batch(build, incoming)
    files = sorted(p.name for p in incoming.iterdir())
    assert files == ["item5-write.batch.json"]
    again = parse_batch_bytes(
        (incoming / files[0]).read_bytes(), source_roots=inbox_mod.source_roots(build.batch)
    )
    assert again.digest == checked.digest
    ids = inbox_mod.job_ids(build, checked)
    assert len(ids) == len(set(ids)) == len(build.refs)
    assert [r.index for r in ids.values()] == list(range(len(build.refs)))
    with pytest.raises(FileExistsError):
        inbox_mod.write_batch(build, incoming)
    with pytest.raises(ValueError):
        inbox_mod.write_batch(inbox_mod.build_batch(plan_mod.load_plan(), "empty"), incoming)


# --- results ----------------------------------------------------------------------------------------------------------


def _jobs_db(path: Path, rows: Mapping[str, Mapping[str, Any]]) -> Path:
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE jobs (job_id TEXT PRIMARY KEY, status TEXT, started_at TEXT, completed_at TEXT, result_json TEXT)"
    )
    for job_id, row in rows.items():
        db.execute(
            "INSERT INTO jobs VALUES (?,?,?,?,?)",
            (
                job_id,
                row["status"],
                row.get("start"),
                row.get("end"),
                json.dumps(row.get("result", {})),
            ),
        )
    db.commit()
    db.close()
    return path


def _done(seconds: int, vram: float, ram: float) -> dict[str, Any]:
    return {
        "status": "completed",
        "start": "2026-12-10T20:00:00+00:00",
        "end": f"2026-12-10T20:{seconds // 60:02d}:{seconds % 60:02d}+00:00",
        "result": {"metadata": {"resource_peaks": {"peak_vram_mib": vram, "peak_ram_mib": ram}}},
    }


def test_collect_reads_exact_ids_read_only(plan: dict[str, Any], tmp_path: Path) -> None:
    build = inbox_mod.build_batch(plan, "item5-read")
    ids = inbox_mod.job_ids(build, inbox_mod.validate(build.batch))
    first, second, third = list(ids)[:3]
    db = _jobs_db(
        tmp_path / "jobs.sqlite3",
        {first: _done(90, 9000, 30000), second: {"status": "running"}, "unrelated": _done(5, 1, 1)},
    )
    emitted = {"jobs": {j: vars(r) for j, r in ids.items()}}
    seen = results_mod.collect(emitted, results_mod.SqliteJobSource(db))
    assert len(seen) == len(ids)
    assert (seen[0].status, seen[0].wall_seconds, seen[0].peak_vram_mib) == (
        "completed",
        90.0,
        9000.0,
    )
    assert seen[1].status == "running" and not seen[1].ok
    assert {o.status for o in seen[2:]} == {"missing"}
    assert third in {o.job_id for o in seen}
    assert "unrelated" not in {o.job_id for o in seen}
    with sqlite3.connect(db) as check:  # nothing was written
        assert check.execute("select count(*) from jobs").fetchone()[0] == 3


# --- report -----------------------------------------------------------------------------------------------------------


def _obs(
    arm: str, role: str, seconds: float, vram: float, ram: float, status: str = "completed"
) -> results_mod.Observation:
    return results_mod.Observation(
        arm, f"{arm}/{role}", role, "inbox", f"{arm}-{role}", status, seconds, vram, ram
    )


def _verdicts(
    plan: dict[str, Any], obs: list[results_mod.Observation], host: report_mod.Host = HOST
) -> dict[str, str]:
    return {r["id"]: r["verdict"] for r in report_mod.evaluate(plan, obs, host)}


def test_floor_verdicts(plan: dict[str, Any]) -> None:
    obs = [
        _obs(
            "A14B-CW", "cold", 100, 9000, 26000
        ),  # need 20000 MiB RAM against a 16 GiB (16384 MiB) floor
        _obs("TI2V-CW", "cold", 80, 8000, 9000),
        _obs("I8-IDEOGRAM", "cold", 50, 5000, 9000),  # need 4000 / 3000: far under 10700 / 16 GiB
        _obs(
            "Q8-QWEN20", "cold", 60, 11500, 40000
        ),  # need 10500 VRAM (holds), 34000 RAM (fails vs 28 GiB)
    ]
    got = _verdicts(plan, obs)
    assert got["V34-ram"] == "fails"
    assert got["I8-ideogram"] == "loose"
    assert got["Q8-qwen20"] == "fails"
    assert got["Q8-qwen21"] == "no_data"
    assert got["V34-ltx"] == "no_data"


def test_proposed_value_is_need_plus_margin_rounded_up(plan: dict[str, Any]) -> None:
    obs = [_obs("I8-IDEOGRAM", "cold", 50, 5000, 9000)]
    figures = {
        f["figure"]: f
        for f in next(r for r in report_mod.evaluate(plan, obs, HOST) if r["id"] == "I8-ideogram")[
            "figures"
        ]
    }
    assert figures["free_vram"]["need_mib"] == 4000
    assert figures["free_vram"]["proposed_mib"] == 4600  # 4000 * 1.15
    assert figures["free_ram"]["proposed_mib"] == 4096  # 3000 * 1.15 = 3450, up to the next 1 GiB


def test_without_baseline_the_floor_needs_one(plan: dict[str, Any]) -> None:
    host = report_mod.Host(total_vram_mib=12282, total_ram_mib=48947)
    assert (
        _verdicts(plan, [_obs("I8-IDEOGRAM", "cold", 50, 5000, 9000)], host)["I8-ideogram"]
        == "needs_baseline"
    )


def test_failed_runs_do_not_count(plan: dict[str, Any]) -> None:
    obs = [_obs("I8-IDEOGRAM", "cold", 50, 5000, 9000, status="failed")]
    assert _verdicts(plan, obs)["I8-ideogram"] == "no_data"


def _pair(
    base: str, trial: str, base_s: float, trial_s: float, ram: float = 20000
) -> list[results_mod.Observation]:
    return [
        _obs(base, "cold", base_s / 2, 8000, ram),
        _obs(base, "warm", base_s / 2, 8000, ram),
        _obs(trial, "cold", trial_s / 2, 8000, ram),
        _obs(trial, "warm", trial_s / 2, 8000, ram),
    ]


def test_setting_verdicts(plan: dict[str, Any]) -> None:
    safe = report_mod.Host(12282, 48947, 1000, 6000, device_events=0)
    assert (
        _verdicts(plan, _pair("TI2V-CW", "KEEPWARM-TI2V", 200, 120), safe)["V35-keepwarm"] == "gain"
    )
    assert (
        _verdicts(plan, _pair("TI2V-CW", "KEEPWARM-TI2V", 200, 190), safe)["V35-keepwarm"]
        == "leave_alone"
    )
    assert (
        _verdicts(plan, _pair("TI2V-CW", "KEEPWARM-TI2V", 200, 120), HOST)["V35-keepwarm"]
        == "unconfirmed"
    )
    events = report_mod.Host(12282, 48947, 1000, 6000, device_events=2)
    assert (
        _verdicts(plan, _pair("TI2V-CW", "KEEPWARM-TI2V", 200, 120), events)["V35-keepwarm"]
        == "leave_alone"
    )
    low_ram = _pair("TI2V-CW", "KEEPWARM-TI2V", 200, 120, ram=48000)  # 947 MiB free
    assert _verdicts(plan, low_ram, safe)["V35-keepwarm"] == "leave_alone"
    assert _verdicts(plan, [], safe)["V35-pinned"] == "no_data"


def test_report_renders_and_changes_nothing(plan: dict[str, Any]) -> None:
    report = report_mod.build_report(plan, "d", [_obs("I8-IDEOGRAM", "cold", 50, 5000, 9000)], HOST)
    text = report_mod.render_markdown(report)
    assert text.startswith("# LIMITS-AUDIT item 5: 48 GB host re-baseline")
    report["host"]["total_ram_mib"] = round(63.8 * 1024)
    assert "item 5: 64 GB host re-baseline" in report_mod.render_markdown(report)
    assert "I8-ideogram" in text and "no limit, catalog version or setting is edited" in text
    assert report["runs"][0]["lowest_free_vram_mib"] == 12282 - 5000


# --- direct -----------------------------------------------------------------------------------------------------------


class FakeExecutor:
    def __init__(self, errors: Mapping[str, str] | None = None) -> None:
        self.calls: list[str] = []
        self.errors = dict(errors or {})
        self.finished = 0

    def check_ready(self, arm: str, spec: Mapping[str, Any]) -> None:
        pass

    def finish_arm(self) -> None:
        self.finished += 1

    def run(self, arm: str, spec: Mapping[str, Any], run: plan_mod.Run) -> Mapping[str, Any]:
        self.calls.append(run.label)
        if run.label in self.errors:
            return {"status": "failed", "error": self.errors[run.label]}
        return {
            "status": "completed",
            "wall_seconds": 60.0,
            "peak_vram_mib": 9000.0,
            "peak_ram_mib": 20000.0,
        }


QUIET = Guards(app_running=lambda: False, forge_listening=lambda: None)


def _run(
    plan: dict[str, Any], tmp_path: Path, executor: Any, **kw: Any
) -> direct_mod.DirectOutcome:
    kw.setdefault("guards", QUIET)
    kw.setdefault("comfy_listening", lambda: False)
    return direct_mod.run_direct(
        plan,
        expected_digest=plan_mod.plan_digest(plan),
        workdir=tmp_path / "w",
        executor=executor,
        **kw,
    )


def test_direct_runs_each_arm_once_and_skips_ltx_without_attestation(
    plan: dict[str, Any], tmp_path: Path
) -> None:
    fake = FakeExecutor()
    out = _run(plan, tmp_path, fake)
    assert "LTX-CW" in out.skipped and "attest" in out.skipped["LTX-CW"]
    assert fake.calls == [
        "PIN-A14B/cold",
        "PIN-A14B/warm",
        "PIN-TI2V/cold",
        "PIN-TI2V/cold_again",
        "KEEPWARM-TI2V/cold",
        "KEEPWARM-TI2V/warm",
    ]
    saved = json.loads((tmp_path / "w" / direct_mod.RESULTS_FILE).read_text(encoding="utf-8"))
    assert len(saved) == 6
    with pytest.raises(RunRefused, match="already submitted"):
        _run(plan, tmp_path, FakeExecutor())


def test_direct_with_attestation_runs_ltx(plan: dict[str, Any], tmp_path: Path) -> None:
    fake = FakeExecutor()
    out = _run(plan, tmp_path, fake, arms=["LTX-CW"], attested=True)
    assert out.complete and fake.calls == ["LTX-CW/cold", "LTX-CW/warm"]


def test_direct_stops_on_device_loss(plan: dict[str, Any], tmp_path: Path) -> None:
    fake = FakeExecutor({"PIN-A14B/cold": "CUDA error: unspecified launch failure"})
    out = _run(plan, tmp_path, fake)
    assert out.stopped and fake.calls == ["PIN-A14B/cold"] and fake.finished == 1


def test_direct_refusals_start_nothing(plan: dict[str, Any], tmp_path: Path) -> None:
    fake = FakeExecutor()
    with pytest.raises(RunRefused, match="digest"):
        direct_mod.run_direct(
            plan, expected_digest="x", workdir=tmp_path, executor=fake, guards=QUIET
        )
    busy = Guards(app_running=lambda: True, forge_listening=lambda: None)
    with pytest.raises(RunRefused, match="StableNew is running"):
        _run(plan, tmp_path, fake, guards=busy)
    forge = Guards(app_running=lambda: False, forge_listening=lambda: "http://127.0.0.1:7861")
    with pytest.raises(RunRefused, match="Forge"):
        _run(plan, tmp_path, fake, guards=forge)
    with pytest.raises(RunRefused, match="8188"):
        _run(plan, tmp_path, fake, comfy_listening=lambda: True)
    assert fake.calls == [] and not (tmp_path / "w").exists()


# --- command line -----------------------------------------------------------------------------------------------------


def test_cli_dry_run_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["--dry-run", "--workdir", str(tmp_path / "w")]) == cli.EXIT_OK
    assert PLAN_DIGEST in capsys.readouterr().out
    assert not (tmp_path / "w").exists()


def test_cli_emit_then_report(
    bindings: dict[str, Any], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    bfile = tmp_path / "bindings.json"
    bfile.write_text(json.dumps(bindings), encoding="utf-8")
    digest = plan_mod.plan_digest(plan_mod.load_plan(bindings=bindings))
    common = ["--bindings", str(bfile), "--workdir", str(tmp_path / "w")]
    assert (
        cli.main(
            [
                "--emit-batch",
                "--plan-digest",
                "wrong",
                "--inbox-root",
                str(tmp_path / "ib"),
                *common,
            ]
        )
        == cli.EXIT_REFUSED
    )
    assert (
        cli.main(
            ["--emit-batch", "--plan-digest", digest, "--inbox-root", str(tmp_path / "ib"), *common]
        )
        == cli.EXIT_OK
    )
    emitted = json.loads((tmp_path / "w" / cli.EMITTED_FILE).read_text(encoding="utf-8"))
    assert len(emitted["jobs"]) == 8
    assert len(list((tmp_path / "ib" / "incoming").glob("*.batch.json"))) == 1
    by_arm: dict[str, list[str]] = {}
    for job_id, ref in emitted["jobs"].items():
        by_arm.setdefault(ref["arm"], []).append(job_id)
    rows = {j: _done(60, 5000, 9000) for j in by_arm["I8-IDEOGRAM"]}
    db = _jobs_db(tmp_path / "jobs.sqlite3", rows)
    code = cli.main(
        [
            "--report",
            "--jobs-db",
            str(db),
            "--baseline-vram-mib",
            "1000",
            "--baseline-ram-mib",
            "6000",
            *common,
        ]
    )
    assert code == cli.EXIT_INCOMPLETE  # most arms have no data yet
    assert "I8-ideogram" in capsys.readouterr().out
    report = json.loads((tmp_path / "w" / "report.json").read_text(encoding="utf-8"))
    assert {r["id"]: r["verdict"] for r in report["limits"]}["I8-ideogram"] == "loose"
    assert (
        cli.main(["--report", "--jobs-db", str(db), "--workdir", str(tmp_path / "w")])
        == cli.EXIT_REFUSED
    )  # other bindings


def test_pin_ti2v_differs_from_ti2v_cw_only_in_the_pinned_memory_flag() -> None:
    """LIMITS-PIN-TI2V: the pinned-memory trial of TI2V-5B changes one thing, the launch flag."""

    arms = plan_mod.load_plan()["arms"]
    base, trial = dict(arms["TI2V-CW"]), dict(arms["PIN-TI2V"])
    assert trial.pop("launch") == {"remove_flags": ["--disable-pinned-memory"]}
    assert "launch" not in base
    # Only the route (inbox vs direct) and the notes that go with it may differ besides the flag.
    for key in ("route", "intent", "why_direct", "note"):
        base.pop(key, None)
        trial.pop(key, None)
    assert base == trial
