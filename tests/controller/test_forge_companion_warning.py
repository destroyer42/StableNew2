"""FORGE-COMPANION-WARN: an old installed face-repair add-on is named once."""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import Mock

import pytest

from src.controller.app_controller_services.application_runtime_coordinator import (
    ApplicationRuntimeCoordinator,
)
from src.utils.forge_companion_check import stale_companion_warning
from src.utils.managed_forge_runtime import DEFAULT_MANIFEST

_SCRIPT = "scripts/stablenew_adetailer_local.py"
_SHIPPED = (
    Path(DEFAULT_MANIFEST).resolve().parent.parent
    / "tools/forge_extensions/stablenew-adetailer-local"
    / _SCRIPT
).read_text(encoding="utf-8")
_VERSION = re.search(r'^COMPANION_VERSION = "([^"]+)"$', _SHIPPED, re.MULTILINE)[1]


def _at(version: str) -> str:
    return _SHIPPED.replace(f'COMPANION_VERSION = "{_VERSION}"', f'COMPANION_VERSION = "{version}"')


def _install(root: Path, text: str) -> Path:
    path = root / "data/extensions/stablenew-adetailer-local" / _SCRIPT
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    return root


def test_an_older_installed_copy_warns(tmp_path: Path) -> None:
    old = _at("0.9.0")
    assert old != _SHIPPED

    warning = stale_companion_warning(_install(tmp_path, old))

    assert warning is not None
    assert "installed 0.9.0" in warning and f"ships {_VERSION}" in warning


@pytest.mark.parametrize(
    "text",
    [_SHIPPED, _at("999.0.0")],
    ids=["same", "newer"],
)
def test_a_current_or_newer_copy_is_silent(tmp_path: Path, text: str) -> None:
    assert stale_companion_warning(_install(tmp_path, text)) is None


def test_no_installed_copy_is_silent(tmp_path: Path) -> None:
    assert stale_companion_warning(tmp_path) is None


def test_the_check_runs_once_and_shows_in_the_status_bar() -> None:
    app = Mock()
    coordinator = ApplicationRuntimeCoordinator(
        job_controller=None, webui_connection_controller=None, spawn=Mock()
    )
    coordinator.on_webui_ready(app)
    coordinator.on_webui_ready(app)
    app._background_tasks.submit.assert_called_once()

    show = app._background_tasks.submit.call_args.kwargs["on_result"]
    show(None)
    app._update_status.assert_not_called()
    show("old add-on")
    app._update_status.assert_called_once_with("old add-on")
