"""The startup report on a fixture log."""

from __future__ import annotations

import pytest

from tools.startup_report import build_report, main, read_log

pytestmark = pytest.mark.tool_nightly

LOG = """\
import time: self [us] | cumulative | imported package
import time:      1000 |       1000 |     PIL._imaging
import time:      2000 |       3000 |   PIL.Image
import time:       500 |       3500 | src.gui.main_window_v2
2026-12-13 10:00:00,000 - src.utils.startup_timing - INFO - Startup timing: window shown after 4200 ms
2026-12-13 10:00:00,100 - src.utils.startup_timing - INFO - Startup timing: first idle after 4300 ms
import time:      1500 |       1500 | requests
"""


def test_report_totals_ranks_and_packages() -> None:
    report = build_report(LOG)
    lines = report.splitlines()

    assert "Process start to window shown: 4200 ms" in lines
    assert "Process start to first idle: 4300 ms" in lines
    assert "Total import time: 5 ms over 4 modules" in lines
    assert "  of which logged before the window was shown: 4 ms" in lines
    slowest = lines.index("30 slowest modules by cumulative time (includes what each one imports)")
    assert lines[slowest + 2].split() == ["1", "3.5", "0.5", "src.gui.main_window_v2"]
    assert lines[slowest + 3].split() == ["2", "3.0", "2.0", "PIL.Image"]
    packages = lines.index("Time by top-level package (self time, so the rows add up to the total)")
    assert lines[packages + 2].split() == ["1", "3.0", "60.0%", "PIL"]


def test_report_reads_a_utf16_redirect_and_says_when_timings_are_missing(tmp_path, capsys) -> None:
    log = tmp_path / "startup.log"
    log.write_text("import time:        10 |         10 | os\n", encoding="utf-16")

    assert "import time:" in read_log(log)
    assert main([str(log)]) == 0
    assert "Process start to window shown: not in this log" in capsys.readouterr().out


def test_report_refuses_a_log_without_import_lines(tmp_path, capsys) -> None:
    log = tmp_path / "startup.log"
    log.write_text("nothing here\n", encoding="utf-8")

    assert main([str(log)]) == 1
    assert "-X importtime" in capsys.readouterr().err
