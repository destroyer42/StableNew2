"""A helper that writes stored test records may not compile them from this computer's saved settings.

``tests/conftest.py`` gives every test its own settings folder. A record writer run another way (as a script, or by
importing a test module) has none, and would store this computer's output folder and engine choice as expected values.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from src.utils.settings_storage import SETTINGS_DIR_ENV, resolve_settings_dir


def require_own_settings(own: Path | None = None) -> None:
    """Stop unless ``STABLENEW_SETTINGS_DIR`` names a folder under the temporary folder (or under ``own``)."""

    in_use = resolve_settings_dir().resolve()
    temporary = [Path(tempfile.gettempdir()), *([own] if own is not None else [])]
    if os.environ.get(SETTINGS_DIR_ENV) and any(
        in_use.is_relative_to(folder.resolve()) for folder in temporary
    ):
        return
    raise SystemExit(
        f"Nothing written: the settings folder in use ({in_use}) is not a temporary one, so the record would take "
        f"this computer's saved settings. Set {SETTINGS_DIR_ENV} to an empty folder under {temporary[0]} and run again."
    )
