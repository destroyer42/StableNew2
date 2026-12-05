"""PHONE-REFUSAL-REASON: every refused answer the PC sends a phone says why in its log line, in closed codes only.

The refusal tally (``tools/diagnostics/refusal_tally.py``) counts those lines by code. Hermetic: no gateway, no files
but the temp folder.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest

from src.app.review_gateway_protocol import DETAILS, REASON_CODES
from src.app.review_gateway_sync import _log_request_timing
from tools.diagnostics import refusal_tally

LOGGER = "src.app.review_gateway_sync"
SECRET = "a private prompt about a named person"
NOW = "2026-12-05T12:00:00.000Z"


def _request(
    kind: str = "control_request", step: str = "prepare", created: str = NOW
) -> dict[str, Any]:
    return {
        "record_id": "11111111-2222-4333-8444-555555555555",
        "kind": kind,
        "created_at": created,
        kind: {"params": {"step": step}, "prompt": SECRET},
    }


def _lines(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if "answered a phone" in r.getMessage()]


def test_a_refused_request_names_its_reason_and_detail(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        _log_request_timing(
            _request("action_request"),
            "refused",
            0.05,
            "admission_refused",
            {"detail": "compile_failed", "note": SECRET},
        )
    [line] = _lines(caplog)
    assert "action request (prepare, refused)" in line
    assert line.endswith(", reason=admission_refused, detail=compile_failed")
    assert SECRET not in line and "11111111" not in line


def test_a_refusal_without_a_detail_says_none(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        _log_request_timing(_request(step="confirm"), "refused", 0.01, "summary_changed", {})
    [line] = _lines(caplog)
    assert "control request (confirm, refused)" in line
    assert line.endswith(", reason=summary_changed, detail=none")


def test_an_answer_that_is_not_a_refusal_has_no_reason(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        _log_request_timing(_request(), "applied", 0.01, "", {"detail": "compile_failed"})
    [line] = _lines(caplog)
    assert "reason=" not in line and "detail=" not in line


def test_a_code_outside_the_closed_lists_is_logged_as_other(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        _log_request_timing(_request(), "refused", 0.01, SECRET, {"detail": SECRET})
    [line] = _lines(caplog)
    assert line.endswith(", reason=other, detail=none")
    assert SECRET not in line


@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("decision", "decision (record, refused)"),
        ("admin_request", "admin request (record, refused)"),
        ("something_new", "record (record, refused)"),
    ],
)
def test_a_refused_record_with_no_timing_is_still_logged(
    caplog: pytest.LogCaptureFixture, kind: str, expected: str
) -> None:
    raw = {"record_id": "11111111-2222-4333-8444-555555555555", "kind": kind, "prompt": SECRET}
    with caplog.at_level(logging.INFO, logger=LOGGER):
        _log_request_timing(raw, "refused", 0.01, "digest_mismatch", {})
    [line] = _lines(caplog)
    assert expected in line
    assert line.endswith(", reason=digest_mismatch, detail=none")
    assert SECRET not in line


def test_a_refused_request_whose_time_cannot_be_read_is_still_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        _log_request_timing(_request(created="not a time"), "refused", 0.01, "invalid_record", {})
    [line] = _lines(caplog)
    assert "control request (prepare, refused), reason=invalid_record, detail=none" in line


def test_an_applied_decision_and_a_raw_that_is_no_record_are_not_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        _log_request_timing({"kind": "decision"}, "applied", 0.01, "", {})
        _log_request_timing("not a record", "applied", 0.01, "", {})
        _log_request_timing({"kind": ["decision"]}, "refused", 0.01, "invalid_record", {})
    assert len(_lines(caplog)) == 1  # only the refused one, as a record of no known kind


def test_every_closed_code_is_one_the_tally_reads() -> None:
    for code in REASON_CODES | DETAILS:
        found = refusal_tally._PHONE_CODES.search(f"reason={code}, detail={code}")
        assert found and found["reason"] == code and found["detail"] == code


def test_the_tally_counts_the_logged_lines_by_code(
    caplog: pytest.LogCaptureFixture, tmp_path: Path
) -> None:
    with caplog.at_level(logging.INFO, logger=LOGGER):
        for _ in range(3):
            _log_request_timing(
                _request(), "refused", 0.01, "admission_refused", {"detail": "compile_failed"}
            )
        _log_request_timing(_request(step="confirm"), "refused", 0.01, "summary_changed", {})
        _log_request_timing({"kind": "decision"}, "refused", 0.0, "digest_mismatch", {})
        _log_request_timing(_request(), "applied", 0.01, "", {})
    older = "Review gateway answered a phone action request (prepare, refused): read 0.0 s after it reached the gateway"
    records = [
        {"level": "INFO", "ts": "2026-12-05T10:00:00.000-05:00", "logger": LOGGER, "message": text}
        for text in [*_lines(caplog), older]
    ]
    (tmp_path / "stablenew.log.jsonl").write_text(
        "\n".join(json.dumps(record) for record in records) + "\n", encoding="utf-8"
    )

    tally = refusal_tally.read_logs(tmp_path)

    assert tally.phone_refusals == 6
    assert dict(tally.phone_reasons) == {
        ("control request", "prepare", "admission_refused", "compile_failed"): 3,
        ("control request", "confirm", "summary_changed", "none"): 1,
        ("decision", "record", "digest_mismatch", "none"): 1,
        ("action request", "prepare", "not_logged", "none"): 1,
    }
    report = refusal_tally.render(tally, tmp_path, 3)
    assert "admission_refused  compile_failed" in report
    assert "not_logged" in report
    assert SECRET not in report
