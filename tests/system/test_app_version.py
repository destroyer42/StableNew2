"""The full version: MAJOR.MINOR from the file plus the commit count since it changed."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from src.utils import app_version as module
from src.utils.app_version import STAMP_FILE_NAME, VERSION_FILE_NAME, resolve_version


def _git(root: Path, *args: str) -> None:
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(
        ["git", "-C", str(root), *identity, "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
    )


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "--allow-empty", "--no-verify", "-m", message)


def test_patch_is_the_commit_count_since_the_version_file_changed(tmp_path: Path) -> None:
    _git(tmp_path, "init")
    (tmp_path / VERSION_FILE_NAME).write_text("1.1\n", encoding="utf-8")
    _commit(tmp_path, "version")
    assert resolve_version(tmp_path) == "1.1.0"

    _commit(tmp_path, "one")
    _commit(tmp_path, "two")
    assert resolve_version(tmp_path) == "1.1.2"

    (tmp_path / VERSION_FILE_NAME).write_text("1.2\n", encoding="utf-8")
    _commit(tmp_path, "bump")
    assert resolve_version(tmp_path) == "1.2.0"


@pytest.mark.parametrize(
    ("stamp", "expected"),
    [(None, "1.1.0+unknown"), ("1.1.7", "1.1.7"), ("1.0.9", "1.1.0+unknown")],
)
def test_without_git_a_matching_stamp_is_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stamp: str | None, expected: str
) -> None:
    def missing(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("git")

    monkeypatch.setattr(module.subprocess, "run", missing)
    (tmp_path / VERSION_FILE_NAME).write_text("1.1\n", encoding="utf-8")
    if stamp is not None:
        (tmp_path / STAMP_FILE_NAME).write_text(f"{stamp}\n", encoding="utf-8")

    assert resolve_version(tmp_path) == expected


def test_a_missing_version_file_does_not_raise(tmp_path: Path) -> None:
    assert resolve_version(tmp_path) == "0+unknown"


def test_the_version_is_resolved_once_per_process(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    monkeypatch.setattr(module, "resolve_version", lambda: calls.append(1) or "1.1.3")
    module.app_version.cache_clear()
    try:
        assert (module.app_version(), module.app_version()) == ("1.1.3", "1.1.3")
        assert calls == [1]
    finally:
        module.app_version.cache_clear()
