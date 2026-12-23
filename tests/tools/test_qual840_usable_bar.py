"""LEDGER-RECONCILE: the USABLE bar, the tool writes and the staleness flag (CPU only, no host)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.video import video_eval_rating_task as rating_task
from tools import review_gateway_rating
from tools.qualification.system840 import ledger as ledger_mod
from tools.qualification.system840 import record, staleness
from tools.qualification.system840.cli import main as cli_main
from tools.qualification.system840.statuses import Status

pytestmark = pytest.mark.tool_nightly

SHA = "0123456789abcdef0123456789abcdef01234567"


def _run(**changes):
    item = {
        "kind": "production_workflow",
        "claim": "one canonical run",
        "source": "job:run-1",
        "date": "2026-12-01",
        "exact_source": SHA,
        "result": "PASS",
        "peaks": {"vram_peak_gb": 10.5, "ram_free_min_gb": 6.0},
    }
    return {**item, **changes}


def _rating(verdict: str = "KEEP", **changes):
    item = {
        "kind": "owner_rating",
        "claim": "owner kept it",
        "source": "sitting:s1",
        "date": "2026-12-02",
        "verdict": verdict,
        "rated_by": "owner",
        "sitting_id": "s1",
    }
    return {**item, **changes}


def _entry(*evidence, identity=None) -> ledger_mod.Entry:
    return ledger_mod.Entry(
        {
            "id": "T.row",
            "identity": identity or {"workflow": "wf@1.0.0"},
            "evidence": [{"id": f"e{i}", **e} for i, e in enumerate(evidence, 1)],
            "qualification": dict.fromkeys(("resource", "quality", "integration"), "NOT TESTED"),
        }
    )


_OFFLINE = {"kind": "offline_contract", "claim": "c", "source": "record:x", "date": "2026-12-01"}
_STANDALONE = {**_OFFLINE, "kind": "standalone_feasibility", "exact_source": SHA}


@pytest.mark.parametrize(
    ("evidence", "expected"),
    [
        ((), Status.NOT_TESTED),
        ((_OFFLINE,), Status.NOT_TESTED),
        ((_STANDALONE,), Status.FEASIBLE),
        ((_run(peaks={"vram_peak_gb": 10.5}),), Status.FEASIBLE),  # no host-RAM figure
        ((_run(result="FAILED: out of memory"),), Status.FEASIBLE),
        ((_run(exact_source="unverified: no sha"),), Status.FEASIBLE),
        ((_run(),), Status.PARTIALLY_QUALIFIED),
        ((_rating(),), Status.PARTIALLY_QUALIFIED),
        ((_run(), _rating("FAIL")), Status.PARTIALLY_QUALIFIED),
        ((_run(), _rating(rated_by="")), Status.PARTIALLY_QUALIFIED),
        ((_run(), _rating()), Status.USABLE),
        ((_run(surface="driver"), _rating("PASS")), Status.USABLE),
        # the newest rating decides, whatever order the items were appended in
        (
            (_run(), _rating("PASS"), _rating("FAIL", date="2026-12-03")),
            Status.PARTIALLY_QUALIFIED,
        ),
        (
            (_run(), _rating("FAIL", date="2026-12-03"), _rating("PASS")),
            Status.PARTIALLY_QUALIFIED,
        ),
        ((_run(), _rating("FAIL"), _rating("PASS", date="2026-12-03")), Status.USABLE),
        ((_run(), _rating("PASS"), _rating("FAIL")), Status.PARTIALLY_QUALIFIED),  # tie: FAIL wins
        ((_run(), _rating("FAIL"), _rating("PASS")), Status.PARTIALLY_QUALIFIED),
    ],
)
def test_status_transitions(evidence, expected) -> None:
    assert ledger_mod.derive_status(_entry(*evidence)) == expected


def test_the_bar_carries_across_a_patch_bump_but_not_a_minor_one() -> None:
    bound = {"applies_to": {"workflow": "wf@1.0.0"}}
    evidence = (_run(**bound), _rating(**bound))
    patched = _entry(*evidence, identity={"workflow": "wf@1.0.7"})
    assert ledger_mod.derive_status(patched) == Status.USABLE
    bumped = _entry(*evidence, identity={"workflow": "wf@1.1.0"})
    assert ledger_mod.derive_status(bumped) == Status.NOT_TESTED


@pytest.fixture
def copy_of_ledger(tmp_path: Path) -> Path:
    path = tmp_path / "ledger.v1.json"
    shutil.copyfile(ledger_mod.LEDGER_PATH, path)
    return path


def _row(path: Path, capability: str) -> ledger_mod.Entry:
    entry = ledger_mod.load_ledger(path).get(capability)
    assert entry is not None
    return entry


def _new_run(**changes):
    args = {
        "claim": "one canonical run",
        "source": "job:run-1",
        "exact_source": SHA,
        "on": "2026-12-01",
        "vram_peak_gb": 10.5,
        "ram_free_min_gb": 6.0,
        "applies_to": {},
    }
    return record.run_evidence(**{**args, **changes})


def test_a_run_then_a_keep_makes_a_row_usable_and_repeats_change_nothing(
    copy_of_ledger: Path,
) -> None:
    capability = "VID-Q1.svd-xt-native"
    newline = b"\r\n" if b"\r\n" in copy_of_ledger.read_bytes() else b"\n"
    first = record.add_evidence(capability, _new_run(), ledger_path=copy_of_ledger)
    assert first.status == Status.PARTIALLY_QUALIFIED and first.has_run and not first.has_pass
    second = record.add_evidence(capability, _rating(), ledger_path=copy_of_ledger)
    assert second.status == Status.USABLE and second.changed
    assert _row(copy_of_ledger, capability).status == Status.USABLE
    before = copy_of_ledger.read_bytes()
    again = record.add_evidence(capability, _rating(), ledger_path=copy_of_ledger)
    assert not again.changed and again.evidence_id == second.evidence_id
    assert copy_of_ledger.read_bytes() == before
    assert before.endswith(newline) and (newline == b"\n") == (b"\r\n" not in before)
    revoked = record.add_evidence(
        capability, _rating("FAIL", date="2026-12-03"), ledger_path=copy_of_ledger
    )
    assert revoked.status == Status.PARTIALLY_QUALIFIED and not revoked.has_pass
    assert _row(copy_of_ledger, capability).status == Status.PARTIALLY_QUALIFIED


def test_a_held_row_keeps_its_hold_when_the_bar_is_met(copy_of_ledger: Path) -> None:
    capability = "IMG-Q4.forge-vs-comfy-still"
    bound = record.bound_identity(_row(copy_of_ledger, capability).identity)
    record.add_evidence(capability, _new_run(applies_to=bound), ledger_path=copy_of_ledger)
    result = record.add_evidence(capability, _rating(), ledger_path=copy_of_ledger)
    assert result.status == Status.HOLD and result.has_run and result.has_pass
    assert "decision stands" in result.message()


def test_writes_that_cannot_be_valid_are_refused(copy_of_ledger: Path) -> None:
    before = copy_of_ledger.read_bytes()
    with pytest.raises(record.RecordRefused, match="no capability"):
        record.add_evidence("nope", _new_run(), ledger_path=copy_of_ledger)
    with pytest.raises(record.RecordRefused, match="YYYY-MM-DD"):
        _new_run(on="last week")
    with pytest.raises(record.RecordRefused, match="host-RAM"):
        _new_run(ram_free_min_gb=None)
    with pytest.raises(record.RecordRefused, match="rated_by"):
        record.add_evidence(
            "VID-Q1.svd-xt-native", _rating(rated_by=""), ledger_path=copy_of_ledger
        )
    assert copy_of_ledger.read_bytes() == before


def _sitting(monkeypatch: pytest.MonkeyPatch, status: str, outcome=None) -> None:
    spec = SimpleNamespace(task_id="s1")
    monkeypatch.setattr(rating_task, "load_rating_specs", lambda folder: [(Path("s1"), spec, "")])
    monkeypatch.setattr(review_gateway_rating, "sitting_status", lambda folder, task: status)

    def sitting_outcome(_spec):
        if outcome is None:
            raise rating_task.OutcomeRefused("per-picture ranking")
        return outcome

    monkeypatch.setattr(rating_task, "sitting_outcome", sitting_outcome)


def _rate(tmp_path: Path, sitting: str = "s1"):
    return record.rating_evidence(
        sitting_id=sitting,
        verdict="KEEP",
        rated_by="owner",
        claim="kept",
        folder=tmp_path,
        applies_to={},
        on="2026-12-02",
    )


def test_a_rating_needs_a_registered_finished_sitting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _sitting(monkeypatch, "done", {"result_sha256": "a" * 64})
    with pytest.raises(record.RecordRefused, match="no registered"):
        _rate(tmp_path, "other")
    assert _rate(tmp_path)["result_sha256"] == "a" * 64
    _sitting(monkeypatch, "done")
    item = _rate(tmp_path)
    assert item["source"] == "sitting:s1" and "result_sha256" not in item
    _sitting(monkeypatch, "open")
    with pytest.raises(record.RecordRefused, match="not finished"):
        _rate(tmp_path)


def test_cli_writes_a_run_and_prints_the_count(
    monkeypatch: pytest.MonkeyPatch, copy_of_ledger: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    load = ledger_mod.load_ledger
    monkeypatch.setattr(ledger_mod, "LEDGER_PATH", copy_of_ledger)
    monkeypatch.setattr(ledger_mod, "load_ledger", lambda path=copy_of_ledger: load(path))
    command = [
        "record-run",
        "--capability=VID-Q1.svd-xt-native",
        "--claim=run",
        "--source=job:run-1",
        f"--exact-source={SHA}",
        "--date=2026-12-01",
        "--vram-gb=10.5",
        "--ram-free-min-gb=6",
    ]
    assert cli_main(command) == 0
    assert "status PARTIALLY QUALIFIED" in capsys.readouterr().out
    assert cli_main(["record-run", "--capability=nope", *command[2:]]) == 3
    capsys.readouterr()
    assert cli_main(["usable", "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["line"].startswith("Qualification ledger: ")
    assert sum(report["by_status"].values()) == report["capabilities"]


def _ledger_of(entry: ledger_mod.Entry, modules: list[str]) -> list[ledger_mod.Entry]:
    entry.data["reachability"] = {"modules": modules}
    entry.data["status"] = "PARTIALLY QUALIFIED"
    return [entry]


def test_staleness_flags_code_newer_than_the_run() -> None:
    rows = _ledger_of(_entry(_run(), {**_STANDALONE, "date": "2026-12-05"}), ["src/a.py"])
    [stale] = staleness.find_stale(rows, lambda paths: ("2026-12-03", "abc1234"))
    assert (stale.evidence_date, stale.code_date, stale.commit) == (
        "2026-12-01",  # the canonical run, not the later standalone note
        "2026-12-03",
        "abc1234",
    )
    assert staleness.find_stale(rows, lambda paths: ("2026-12-01", "abc1234")) == []
    month = _ledger_of(_entry({**_STANDALONE, "date": "2026-10"}), ["src/a.py"])
    assert staleness.find_stale(month, lambda paths: ("2026-10-02", "abc1234"))
    unproven = _ledger_of(_entry(_OFFLINE), ["src/a.py"])
    assert staleness.find_stale(unproven, lambda paths: ("2027-01-01", "abc1234")) == []


def test_staleness_exit_codes(monkeypatch: pytest.MonkeyPatch) -> None:
    found = [staleness.Stale("T.row", "USABLE", "2026-12-01", "2026-12-03", "abc1234")]
    monkeypatch.setattr(staleness, "find_stale", lambda ledger, last_change: found)
    monkeypatch.setattr(staleness, "_git", lambda root, *args: "false")
    assert staleness.main([]) == 0
    assert staleness.main(["--check"]) == 1
    assert cli_main(["stale", "--check"]) == 1
    monkeypatch.setattr(staleness, "_git", lambda root, *args: "true")  # shallow clone
    assert staleness.main(["--check"]) == 0


def test_an_idle_batch_packet_writes_its_run_and_rating_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, copy_of_ledger: Path
) -> None:
    _sitting(monkeypatch, "done")
    capability = "VID-Q1.svd-xt-native"
    packet = {
        "batch_id": "made-up-batch",
        "job_ids": ["j1", "j2"],
        "peaks": {"peak_vram_mib": 10240.0, "peak_ram_mib": 30720.0, "app_commit": SHA},
        "sitting_id": "s1",
        "rated_by": "owner",
        "verdict": "KEEP",
        "rated_on": "2026-12-02",
        "supports": "",
        "capability": capability,
    }

    def write() -> list[record.Recorded]:
        return record.record_batch(packet, folder=tmp_path, ledger_path=copy_of_ledger)

    first = write()
    text = copy_of_ledger.read_bytes()

    assert [r.changed for r in first] == [True, True]
    assert first[-1].has_run and first[-1].has_pass
    assert [r.changed for r in write()] == [False, False]
    assert copy_of_ledger.read_bytes() == text
    with pytest.raises(record.RecordRefused, match="no capability"):
        record.record_batch({**packet, "capability": "nope"}, folder=tmp_path)
