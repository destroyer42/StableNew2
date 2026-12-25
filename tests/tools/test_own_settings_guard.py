"""A writer of stored test records refuses this computer's saved settings."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.helpers.own_settings import require_own_settings


def test_only_a_temporary_settings_folder_is_accepted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STABLENEW_SETTINGS_DIR", str(tmp_path / "settings"))
    require_own_settings(tmp_path)
    for elsewhere in (str(Path(__file__).resolve().parent), ""):  # "": the computer's own folder
        monkeypatch.setenv("STABLENEW_SETTINGS_DIR", elsewhere)
        with pytest.raises(SystemExit, match="Nothing written"):
            require_own_settings(tmp_path)
