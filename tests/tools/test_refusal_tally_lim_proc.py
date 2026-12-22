"""LIM-PROC: the read-only refusal tally (``tools/diagnostics/refusal_tally.py``) on synthetic logs in a temp folder."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.diagnostics import refusal_tally as tally_tool

pytestmark = pytest.mark.tool_nightly

SECRET = "a private prompt about a named person"


def _line(**fields: object) -> str:
    return json.dumps({"level": "WARNING", "ts": "2026-12-04T10:00:00.000-05:00", **fields})


def _preview(error: str, logger: str = "src.controller.pipeline_controller") -> str:
    return _line(logger=logger, message="Preview build timing", error=error, stage="preview_build")


def _write(folder: Path, name: str, lines: list[str]) -> Path:
    path = folder / name
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _logs(tmp_path: Path) -> Path:
    zimage = "Z-Image-Turbo FP8 (limited support) cannot run this work: width 576 conflicts with fixed 1024"
    qwen = (
        "Qwen-Image 20B FP8 (Comfy) cannot run this work: size 768x1024 is not one of the supported sizes; "
        "adetailer is unsupported; variation seeds are unsupported"
    )
    secret = f"Some Profile cannot run this work: an odd new rule about {SECRET}"
    _write(
        tmp_path,
        "stablenew.log.jsonl",
        [
            *[_preview(zimage)] * 3,
            _preview(qwen),
            _preview(secret),
            _preview("an error that names no profile"),
            # the same refusal is also logged with a traceback: not a second count
            _line(
                logger="src.controller.pipeline_controller",
                level="ERROR",
                message="Failed to build preview jobs",
                exc_text="Traceback ... " + zimage,
            ),
            # a Preview that did not fail
            _line(
                logger="src.controller.pipeline_controller",
                message="Preview build timing",
                error=None,
            ),
            _line(
                logger="src.api.client",
                message="Request GET /sdapi/v1/hypernetworks failed",
                error="404 Client Error",
            ),
            _line(
                logger="src.controller.app_controller_services.pack_model_batch_service",
                level="INFO",
                message=f"[batch] 02_Pack / modelfile did not compile: {zimage}",
            ),
            *[
                _line(
                    logger="src.pipeline.pipeline_runner",
                    level="ERROR",
                    message="[pipeline] execution failed: txt2img error: Runtime admission refused before txt2img: poisoned",
                )
            ]
            * 4,
            _line(
                logger="src.app.review_gateway_sync",
                level="INFO",
                message="Review gateway answered a phone action request (prepare, refused): read 0.0 s after it reached the gateway",
            ),
            "this is not json (prepare, refused)",
        ],
    )
    _write(tmp_path, "stablenew.log.jsonl.1", [_preview(zimage), _preview(qwen)])
    return tmp_path


def test_reasons_are_counted_per_event_and_the_traceback_twin_is_not(tmp_path: Path) -> None:
    tally = tally_tool.read_logs(_logs(tmp_path))
    assert dict(tally.events) == {"preview": 8, "batch": 1, "runtime": 4}
    assert tally.phone_refusals == 1
    zimage = ("preview", "Z-Image-Turbo FP8 (limited support)", "size_conflicts_with_fixed")
    assert tally.reasons[zimage] == 4
    qwen = "Qwen-Image 20B FP8 (Comfy)"
    assert tally.reasons[("preview", qwen, "size_not_in_supported_sizes")] == 2
    assert tally.reasons[("preview", qwen, "adetailer_unsupported")] == 2
    assert tally.reasons[("preview", qwen, "variation_seeds_unsupported")] == 2
    assert tally.reasons[("runtime", "unlabelled", "runtime_admission_refused_poisoned")] == 4
    assert [name for name, _ in tally.files] == ["stablenew.log.jsonl", "stablenew.log.jsonl.1"]


def test_a_limit_refused_three_or_more_times_is_a_candidate_and_a_hold_is_not(
    tmp_path: Path,
) -> None:
    tally = tally_tool.read_logs(_logs(tmp_path))
    picked = tally_tool.candidates(tally, 3)
    assert picked == [("Z-Image-Turbo FP8 (limited support)", "size_conflicts_with_fixed", 5)]
    wider = {(label, code) for label, code, _ in tally_tool.candidates(tally, 2)}
    assert ("Qwen-Image 20B FP8 (Comfy)", "adetailer_unsupported") in wider
    assert not any(code.startswith("runtime_admission_refused") for _, code in wider)
    assert not any(code == "unclassified" for _, code in wider)


def test_the_report_has_reason_codes_and_counts_only(tmp_path: Path) -> None:
    logs = _logs(tmp_path)
    report = tally_tool.render(tally_tool.read_logs(logs), logs, 3)
    assert (
        SECRET not in report and "odd new rule" not in report and "names no profile" not in report
    )
    assert "size_conflicts_with_fixed" in report and "Planning candidates" in report
    assert "unclassified" in report.lower()
    for forbidden in ("Traceback", "576", "1024", "768x1024"):
        assert forbidden not in report


def test_a_reason_without_a_pattern_is_unclassified_and_its_text_is_dropped() -> None:
    assert tally_tool.reason_code(f"nothing like the others {SECRET}") == "unclassified"
    assert (
        tally_tool.reason_code("width 576 conflicts with fixed 1024") == "size_conflicts_with_fixed"
    )
    assert tally_tool.reason_code("steps 12 conflicts with fixed 9") == "steps_conflicts_with_fixed"
    assert (
        tally_tool.reason_code("enable_hr is unsupported (hires fix re-samples the picture)")
        == "enable_hr_unsupported"
    )
    assert (
        tally_tool.reason_code("variation seeds are unsupported") == "variation_seeds_unsupported"
    )
    assert tally_tool.reason_code(
        "a negative prompt is not supported (its semantics were not qualified)"
    ) == ("negative_prompt_unsupported")
    label, reasons = tally_tool.split_refusal("X cannot run this work: a; b")
    assert (label, reasons) == ("X", ["a", "b"])
    assert tally_tool.split_refusal(f"{SECRET}! cannot run this work: a")[0] == "unlabelled"


def test_the_command_is_read_only_and_writes_only_the_requested_report(
    tmp_path: Path, capsys
) -> None:
    logs = tmp_path / "logs"
    logs.mkdir()
    _logs(logs)
    before = {path.name: path.read_bytes() for path in logs.iterdir()}
    out = tmp_path / "out" / "tally.txt"
    assert tally_tool.main(["--logs-dir", str(logs), "--out", str(out), "--threshold", "3"]) == 0
    assert {path.name: path.read_bytes() for path in logs.iterdir()} == before
    assert out.read_text(encoding="utf-8") == capsys.readouterr().out
    assert tally_tool.main(["--logs-dir", str(tmp_path / "missing")]) == 2


def test_an_empty_folder_reports_none(tmp_path: Path) -> None:
    report = tally_tool.render(tally_tool.read_logs(tmp_path), tmp_path, 3)
    assert "Planning candidates" in report and "  none" in report


def test_a_record_with_a_log_match_is_named_beside_its_refusal() -> None:
    from tools.diagnostics import limit_records

    records, _ = limit_records.load_all(limit_records.ROOT)
    shapes = {tally_tool.normalize("width 576 conflicts with fixed 1024")}
    linked = tally_tool.linked_limits(
        "Z-Image-Turbo FP8 (limited support)", "size_conflicts_with_fixed", shapes, records
    )
    assert linked == ["image_profile:z_image_turbo_fp8_scaled@8/Z1r"]
