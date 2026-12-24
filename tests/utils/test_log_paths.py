"""A test run cannot open a log file in a live log folder, here or in a child process it starts."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

from src.utils.log_paths import TEST_LOG_DIR_ENV, resolve_log_path
from src.utils.logger import JsonlFileHandler

REPO = Path(__file__).resolve().parents[2]


def _fake_checkout(root: Path) -> Path:
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.py").write_text("", encoding="utf-8")
    return root


def test_live_log_folders_are_replaced(monkeypatch, tmp_path):
    test_dir = Path(os.environ[TEST_LOG_DIR_ENV])
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))

    assert resolve_log_path(REPO / "logs" / "x.jsonl") == test_dir / "logs" / "x.jsonl"
    assert resolve_log_path(REPO / "logs" / "webui") == test_dir / "logs" / "webui"
    assert resolve_log_path(tmp_path / "local" / "StableNew" / "a.log") == (
        test_dir / "app-data" / "a.log"
    )
    assert resolve_log_path(tmp_path / "logs" / "own.log") == tmp_path / "logs" / "own.log"


def test_the_app_outside_a_test_run_keeps_its_paths(monkeypatch):
    monkeypatch.delenv(TEST_LOG_DIR_ENV)

    assert resolve_log_path("logs/stablenew.log.jsonl") == Path("logs/stablenew.log.jsonl")


def test_the_jsonl_handler_does_not_open_a_live_file(monkeypatch, tmp_path):
    live = _fake_checkout(tmp_path / "live")
    monkeypatch.setenv(TEST_LOG_DIR_ENV, str(tmp_path / "test-logs"))

    handler = JsonlFileHandler(live / "logs" / "stablenew.log.jsonl")
    handler.emit(logging.makeLogRecord({"msg": "made up"}))
    handler.close()

    assert not (live / "logs").exists()
    assert (tmp_path / "test-logs" / "logs" / "stablenew.log.jsonl").is_file()


def test_a_child_process_does_not_open_live_files(tmp_path):
    live = _fake_checkout(tmp_path / "live")
    app_data = tmp_path / "local" / "StableNew"
    script = (
        "import logging, sys\n"
        "from src.utils.logger import attach_jsonl_log_handler, setup_logging\n"
        "setup_logging('INFO', log_file=sys.argv[1])\n"
        "attach_jsonl_log_handler()\n"
        "logging.getLogger('child').error('made up child error')\n"
    )
    env = dict(os.environ)  # carries the test log folder, as for any child a test starts
    env.pop(
        "STABLENEW_JSONL_LOG_PATH", None
    )  # the app's own default: logs/ under the working folder
    env.update(
        PYTHONPATH=str(REPO),
        LOCALAPPDATA=str(tmp_path / "local"),
        **{TEST_LOG_DIR_ENV: str(tmp_path / "test-logs")},
    )

    subprocess.run(
        [sys.executable, "-c", script, str(app_data / "child.log")],
        cwd=live,
        env=env,
        check=True,
        timeout=60,
    )

    assert not (live / "logs").exists() and not app_data.exists()
    for written in ("logs/stablenew.log.jsonl", "app-data/child.log"):
        assert "made up child error" in (tmp_path / "test-logs" / written).read_text("utf-8")
