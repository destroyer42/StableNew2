"""FORGE-COMPANION-WARN: an old installed face-repair add-on is named once."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

import pytest

from src.controller.app_controller import AppController
from src.utils.forge_companion_check import stale_companion_warning
from src.utils.managed_forge_runtime import DEFAULT_MANIFEST

_SCRIPT = "scripts/stablenew_adetailer_local.py"
_SHIPPED = (
    Path(DEFAULT_MANIFEST).resolve().parent.parent
    / "tools/forge_extensions/stablenew-adetailer-local"
    / _SCRIPT
).read_text(encoding="utf-8")


def _install(root: Path, text: str) -> Path:
    path = root / "data/extensions/stablenew-adetailer-local" / _SCRIPT
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return root


def test_an_older_installed_copy_warns(tmp_path: Path) -> None:
    old = _SHIPPED.replace('COMPANION_VERSION = "1.1.0"', 'COMPANION_VERSION = "1.0.0"')
    assert old != _SHIPPED

    warning = stale_companion_warning(_install(tmp_path, old))

    assert warning is not None
    assert "installed 1.0.0" in warning and "ships 1.1.0" in warning


@pytest.mark.parametrize(
    "text",
    [_SHIPPED, _SHIPPED.replace('COMPANION_VERSION = "1.1.0"', 'COMPANION_VERSION = "9.0.0"')],
    ids=["same", "newer"],
)
def test_a_current_or_newer_copy_is_silent(tmp_path: Path, text: str) -> None:
    assert stale_companion_warning(_install(tmp_path, text)) is None


def test_no_installed_copy_is_silent(tmp_path: Path) -> None:
    assert stale_companion_warning(tmp_path) is None


def test_the_check_runs_once_and_shows_in_the_status_bar() -> None:
    controller = AppController.__new__(AppController)
    controller._background_tasks = Mock()
    controller._check_forge_companion_once()
    controller._check_forge_companion_once()
    controller._background_tasks.submit.assert_called_once()

    controller._append_log = Mock()
    controller._update_status = Mock()
    controller._show_companion_warning(None)
    controller._update_status.assert_not_called()
    controller._show_companion_warning("old add-on")
    controller._update_status.assert_called_once_with("old add-on")
