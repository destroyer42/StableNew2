"""Where a log file may be opened during a test run.

``tests/conftest.py`` sets ``STABLENEW_TEST_LOG_DIR``, which child processes inherit. While it is set, every log
writer is sent into that folder instead of a live log folder: the ``logs`` folder of any StableNew checkout (this
one or the running app's, whatever the working directory) or the per-user ``StableNew`` data folder. Outside a
test run the variable is unset and every path is returned unchanged.
"""

from __future__ import annotations

import os
from pathlib import Path

TEST_LOG_DIR_ENV = "STABLENEW_TEST_LOG_DIR"


def resolve_log_path(path: Path | str) -> Path:
    """``path`` itself, or its stand-in under the test log folder when it points into a live log folder."""

    test_dir = os.environ.get(TEST_LOG_DIR_ENV)
    if not test_dir:
        return Path(path)
    full = Path(os.path.realpath(path))
    local = os.environ.get("LOCALAPPDATA")
    if local:
        app_data = Path(os.path.realpath(os.path.join(local, "StableNew")))
        if full.is_relative_to(app_data):
            return Path(test_dir) / "app-data" / full.relative_to(app_data)
    for folder in (full, *full.parents):
        if (
            os.path.normcase(folder.name) == "logs"
            and (folder.parent / "src" / "main.py").is_file()
        ):
            return Path(test_dir) / "logs" / full.relative_to(folder)
    return Path(path)
