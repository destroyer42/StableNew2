"""AUDIT-20B: not-tested ledger rows become inbox batch files or a stated reason. Fixture ledger only."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.app.batch_inbox.validator import parse_batch_bytes
from tools.qualification.system840 import batches

pytestmark = pytest.mark.tool_nightly

PINNED = "VID-Q0.example-720p-1.0.0"


def _row(cid: str, status: str = "NOT TESTED", *, admissible: bool = True, **identity: str) -> dict:
    return {
        "id": cid,
        "arm_id": cid.split(".")[0],
        "status": status,
        "identity": identity,
        "next_test": {"admissible": admissible, "needs_owner_authorization": True},
    }


def _workflow(cid: str, **kwargs: object) -> dict:
    return _row(cid, workflow="wan_example_v1@1.0.0", spec_sha256="ab" * 32, **kwargs)


@pytest.fixture
def ledger_file(tmp_path: Path) -> Path:
    rows = [
        _workflow(PINNED),
        _workflow("VID-Q0.blocked-1.0.0", admissible=False),
        _workflow("VID-Q0.tried-1.0.0", status="FEASIBLE"),
        _row("IMG-Q3.outpaint", backend="forge_webui"),
        _row("VID-Q5.uses-a-workflow", workflow="wan_example_v1@1.0.0"),
        _row("IMG-Q9.done", status="USABLE"),
    ]
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({"capabilities": rows}), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def inbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "batch-inbox"
    monkeypatch.setattr(batches, "default_inbox_root", lambda: root)
    return root


@pytest.fixture
def source(tmp_path: Path) -> Path:
    image = tmp_path / "sources" / "still.png"
    image.parent.mkdir()
    image.write_bytes(b"\x89PNG")
    return image


def _run(ledger_file: Path, out: Path, *extra: str) -> int:
    return batches.main(["--out", str(out), "--ledger", str(ledger_file), *extra])


def test_writes_a_batch_the_inbox_accepts_and_names_its_row(
    ledger_file: Path, source: Path, tmp_path: Path, inbox: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out"

    assert _run(ledger_file, out, "--source", str(source), "--source-root", str(source.parent)) == 0

    (written,) = out.glob("*.batch.json")
    batch = parse_batch_bytes(written.read_bytes(), source_roots=(source.parent,))
    assert written.name == f"{batch.batch_id}.batch.json"
    assert batch.capability == PINNED
    assert batch.supports == "workflow:wan_example_v1@1.0.0"
    assert (batch.review.kind, batch.review.sitting) == ("rating", "scores")
    assert batch.intents[0].workflow == "wan_example_v1"
    assert not inbox.exists()
    text = capsys.readouterr().out
    assert text == (out / batches.REPORT_NAME).read_text(encoding="utf-8")
    assert f"{PINNED}: wrote {written.name} (the ledger asks for your OK" in text
    assert f"IMG-Q3.outpaint: {batches.REASONS['IMG-Q3.outpaint']}" in text
    assert f"VID-Q5.uses-a-workflow: {batches.NO_RECIPE}" in text
    assert "VID-Q0.blocked-1.0.0: the ledger says its next test is not admissible yet" in text
    assert "VID-Q0.tried" not in text and "IMG-Q9.done" not in text


def test_counts_every_state(ledger_file: Path, tmp_path: Path) -> None:
    lines = batches.count_lines(batches.load_ledger(ledger_file))

    assert lines[0] == "Capabilities by state (6 in all):"
    assert {"  USABLE: 1", "  FEASIBLE: 1", "  NOT TESTED: 4", "  HOLD: 0"} <= set(lines)


def test_without_a_source_nothing_is_written(ledger_file: Path, tmp_path: Path) -> None:
    out = tmp_path / "out"

    assert _run(ledger_file, out) == 0

    assert not list(out.glob("*.batch.json"))
    assert f"{PINNED}: {batches.NEEDS_SOURCE}" in (out / batches.REPORT_NAME).read_text("utf-8")


def test_a_source_the_inbox_refuses_is_a_reason_not_a_file(
    ledger_file: Path, source: Path, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()

    assert _run(ledger_file, out, "--source", str(source), "--source-root", str(elsewhere)) == 0

    assert not list(out.glob("*.batch.json"))
    assert "the inbox would refuse it" in (out / batches.REPORT_NAME).read_text("utf-8")


def test_the_batch_id_follows_the_request() -> None:
    first = batches.batch_id_for(PINNED, {"prompt": "a"})

    assert first == batches.batch_id_for(PINNED, {"prompt": "a"})
    assert first != batches.batch_id_for(PINNED, {"prompt": "b"})


@pytest.mark.parametrize("extra", [["--source", "still.png"], ["--source-root", "."]])
def test_source_and_root_go_together(ledger_file: Path, tmp_path: Path, extra: list[str]) -> None:
    with pytest.raises(SystemExit):
        _run(ledger_file, tmp_path / "out", *extra)


def test_refuses_to_write_into_the_live_inbox(ledger_file: Path, inbox: Path) -> None:
    with pytest.raises(SystemExit):
        _run(ledger_file, inbox / "incoming")

    assert not inbox.exists()
