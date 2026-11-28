"""SETTINGS-OUT: the app's settings live in a per-user directory, never in the checkout.

``ConfigManager`` stays the only owner. Every directory here is injected or under ``tmp_path``.
"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from pathlib import Path

import pytest

from src.app import live_update as lu
from src.utils import settings_storage
from src.utils.config import ConfigManager
from src.utils.settings_storage import resolve_settings_dir
from tests.helpers.live_update_repos import git, make_repos

REPO_ROOT = Path(__file__).resolve().parents[2]
NAMES = ("settings.json", "last_settings.json", "pack_overrides.json")


def _manager(tmp_path: Path) -> ConfigManager:
    return ConfigManager(
        presets_dir=tmp_path / "presets",
        packs_dir=tmp_path / "packs",
        global_prompt_dir=tmp_path / "global",
        settings_dir=tmp_path / "user",
    )


def _legacy(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / "presets" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def _snapshot(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in sorted(folder.iterdir())}


# --- Location ------------------------------------------------------------------------------------------------------


def test_resolver_prefers_injection_then_environment_then_the_platform_user_directory(tmp_path):
    environment = {
        "STABLENEW_SETTINGS_DIR": str(tmp_path / "env"),
        "LOCALAPPDATA": str(tmp_path / "local"),
        "XDG_DATA_HOME": str(tmp_path / "xdg"),
    }

    assert resolve_settings_dir(tmp_path / "injected", environ=environment) == tmp_path / "injected"
    assert resolve_settings_dir(environ=environment) == tmp_path / "env"
    del environment["STABLENEW_SETTINGS_DIR"]
    assert resolve_settings_dir(environ=environment, system_name="Windows") == (
        tmp_path / "local" / "StableNew" / "Settings"
    )
    assert resolve_settings_dir(environ={}, system_name="Windows", home_dir=tmp_path) == (
        tmp_path / "AppData" / "Local" / "StableNew" / "Settings"
    )
    assert resolve_settings_dir(environ=environment, system_name="Linux") == (
        tmp_path / "xdg" / "StableNew" / "Settings"
    )
    assert resolve_settings_dir(environ={}, system_name="Linux", home_dir=tmp_path) == (
        tmp_path / ".local" / "share" / "StableNew" / "Settings"
    )
    assert not (tmp_path / "local").exists()  # resolving creates nothing


def test_the_settings_root_is_the_promptpack_root(tmp_path):
    from src.promptpacks.paths import resolve_prompt_pack_dir

    environment = {"LOCALAPPDATA": str(tmp_path)}

    assert (
        resolve_settings_dir(environ=environment, system_name="Windows").parent
        == resolve_prompt_pack_dir(environ=environment, system_name="Windows").parent
    )


def test_a_default_manager_uses_the_environment_override_and_creates_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("STABLENEW_SETTINGS_DIR", str(tmp_path / "env"))

    manager = ConfigManager(presets_dir=tmp_path / "presets")

    assert manager.settings_dir == tmp_path / "env"
    assert manager.settings_path == tmp_path / "env" / "settings.json"
    assert not (tmp_path / "env").exists()


# --- Reads and writes go to the per-user directory -----------------------------------------------------------------


def test_saving_writes_the_user_directory_and_never_the_presets_directory(tmp_path):
    recipe = _legacy(tmp_path, "default.json", '{"txt2img": {"steps": 9}}')
    manager = _manager(tmp_path)
    before = _snapshot(recipe.parent)

    assert manager.save_settings({"output_dir": "D:/out"})
    assert manager.update_settings({"model_dir": "D:/models"})
    assert manager.save_global_negative_state("blurry", False)
    assert manager.save_pack_overrides("hero", {"txt2img": {"steps": 5}})

    assert _snapshot(recipe.parent) == before
    stored = json.loads((tmp_path / "user" / "settings.json").read_text(encoding="utf-8"))
    assert stored == {
        "output_dir": "D:/out",
        "model_dir": "D:/models",
        "global_negative_enabled": False,
    }
    assert _manager(tmp_path).get_pack_overrides("hero") == {"txt2img": {"steps": 5}}
    assert (tmp_path / "user" / "pack_overrides.json").is_file()


# --- One-time migration --------------------------------------------------------------------------------------------


def test_nothing_to_migrate_leaves_the_defaults_and_creates_no_file(tmp_path):
    manager = _manager(tmp_path)

    assert manager.get_setting("output_dir") == "output"
    assert manager.settings_load_error is None
    assert not (tmp_path / "user").exists()


def test_existing_files_are_copied_byte_for_byte_once_and_left_in_place(tmp_path, caplog):
    texts = {
        "settings.json": '{\n  "output_dir": "D:/owner",\n  "comfy_command": ["a", "é"]\n}',
        "last_settings.json": '{"preset": "default"}\n',
        "pack_overrides.json": '{"hero": {"txt2img": {"steps": 5}}}',
    }
    for name, text in texts.items():
        _legacy(tmp_path, name, text)
    caplog.set_level(logging.INFO, logger=settings_storage.__name__)

    first = _manager(tmp_path)
    second = _manager(tmp_path)

    assert first.get_setting("output_dir") == "D:/owner" == second.get_setting("output_dir")
    assert first.get_pack_overrides("hero") == {"txt2img": {"steps": 5}}
    for name, text in texts.items():
        assert (tmp_path / "user" / name).read_bytes() == text.encode("utf-8")
        assert (tmp_path / "presets" / name).read_bytes() == text.encode("utf-8")
        assert sum(f"Moved {name}" in record.getMessage() for record in caplog.records) == 1
    assert [path.name for path in sorted((tmp_path / "user").iterdir())] == sorted(
        NAMES
    )  # no staging files left


def test_a_file_already_at_the_new_location_is_never_overwritten(tmp_path):
    _legacy(tmp_path, "settings.json", '{"output_dir": "D:/old"}')
    target = tmp_path / "user" / "settings.json"
    target.parent.mkdir()
    target.write_text('{"output_dir": "D:/newer"}', encoding="utf-8")

    manager = _manager(tmp_path)

    assert manager.get_setting("output_dir") == "D:/newer"
    assert target.read_text(encoding="utf-8") == '{"output_dir": "D:/newer"}'


def test_a_file_published_while_copying_wins_over_the_legacy_one(tmp_path, monkeypatch):
    _legacy(tmp_path, "settings.json", '{"output_dir": "D:/old"}')
    publish = settings_storage.atomic_publish_bytes

    def racing(path, data):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text('{"output_dir": "D:/other-process"}', encoding="utf-8")
        return publish(path, data)

    monkeypatch.setattr(settings_storage, "atomic_publish_bytes", racing)

    assert _manager(tmp_path).get_setting("output_dir") == "D:/other-process"


@pytest.mark.parametrize("text", ["{not json", "[]", ""])
def test_a_corrupt_old_file_is_not_copied_and_stays_a_recorded_load_error(tmp_path, text, caplog):
    legacy = _legacy(tmp_path, "settings.json", text)
    caplog.set_level(logging.WARNING)

    manager = _manager(tmp_path)

    assert manager.get_setting("output_dir") == "output"  # tolerant: defaults
    assert manager.settings_load_error
    assert manager.settings_path == legacy  # the error names the file to repair
    assert any("settings.json" in record.getMessage() for record in caplog.records)
    assert (
        manager.save_settings({"output_dir": "D:/x"}) is False
    )  # a damaged file is never replaced by defaults
    assert manager.update_settings({"output_dir": "D:/x"}) is False
    assert not (tmp_path / "user").exists()
    assert legacy.read_text(encoding="utf-8") == text

    legacy.write_text('{"output_dir": "D:/repaired"}', encoding="utf-8")
    repaired = _manager(tmp_path)
    assert repaired.get_setting("output_dir") == "D:/repaired"
    assert repaired.settings_path == tmp_path / "user" / "settings.json"


def test_a_failed_copy_still_reads_the_old_values_rather_than_defaults(tmp_path, monkeypatch):
    legacy = _legacy(tmp_path, "settings.json", '{"output_dir": "D:/owner"}')

    def refuse(path, data):
        raise OSError("disk full")

    monkeypatch.setattr(settings_storage, "atomic_publish_bytes", refuse)

    manager = _manager(tmp_path)

    assert manager.get_setting("output_dir") == "D:/owner"
    assert manager.update_settings(
        {"model_dir": "D:/m"}
    )  # saved to the new location, old values kept
    stored = json.loads((tmp_path / "user" / "settings.json").read_text(encoding="utf-8"))
    assert stored == {"output_dir": "D:/owner", "model_dir": "D:/m"}
    assert legacy.read_text(encoding="utf-8") == '{"output_dir": "D:/owner"}'


def test_a_copy_that_does_not_read_back_identically_is_removed(tmp_path, monkeypatch):
    _legacy(tmp_path, "settings.json", '{"output_dir": "D:/owner"}')

    def truncated(path, data):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_bytes(data[:5])
        return Path(path)

    monkeypatch.setattr(settings_storage, "atomic_publish_bytes", truncated)

    manager = _manager(tmp_path)

    assert manager.get_setting("output_dir") == "D:/owner"
    assert not (tmp_path / "user" / "settings.json").exists()


# --- Read-only readers that build no ConfigManager -----------------------------------------------------------------


def test_the_review_archive_reads_the_user_settings_and_falls_back_before_migration(
    tmp_path, monkeypatch
):
    from src.review import archive

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STABLENEW_SETTINGS_DIR", str(tmp_path / "user"))
    _legacy(tmp_path, "settings.json", '{"output_dir": "legacy_out"}')

    assert archive.configured_output_root().name == "legacy_out"
    assert not (tmp_path / "user").exists()  # read-only: no migration, nothing created

    (tmp_path / "user").mkdir()
    (tmp_path / "user" / "settings.json").write_text('{"output_dir": "user_out"}', encoding="utf-8")
    assert archive.configured_output_root().name == "user_out"


# --- The checkout stays clean --------------------------------------------------------------------------------------


def _git_available() -> bool:
    return shutil.which("git") is not None


@pytest.mark.skipif(not _git_available(), reason="needs git")
def test_the_repository_tracks_recipes_and_ignores_the_three_settings_files():
    probe = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        pytest.skip("repository contract needs a git checkout")
    paths = [f"presets/{name}" for name in NAMES]

    tracked = subprocess.run(
        ["git", "ls-files", "presets"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    ).stdout.splitlines()
    ignored = subprocess.run(
        ["git", "check-ignore", *paths], cwd=REPO_ROOT, capture_output=True, text=True, check=False
    ).stdout.splitlines()

    assert not set(paths) & set(tracked)
    assert sorted(ignored) == sorted(paths)
    assert "presets/default.json" in tracked


@pytest.mark.skipif(not _git_available(), reason="needs git")
def test_saving_settings_never_makes_the_updater_see_a_dirty_checkout(tmp_path):
    (tmp_path / "git").mkdir()
    repos = make_repos(tmp_path / "git", {"presets/default.json": "{}\n"})
    # The repository's real ignore rules, as the updated live checkout has them.
    (repos.live / ".git" / "info" / "exclude").write_text(
        (REPO_ROOT / ".gitignore").read_text(encoding="utf-8"), encoding="utf-8"
    )
    new = repos.merge_upstream({"a.txt": "a\n"})
    # What a checkout that has just been updated holds: the owner's old files, untracked, in presets/.
    for name in NAMES:
        (repos.live / "presets" / name).write_text('{"output_dir": "D:/owner"}', encoding="utf-8")
    manager = ConfigManager(presets_dir=repos.live / "presets", settings_dir=tmp_path / "user")

    assert manager.update_settings({"model_dir": "D:/m"})
    assert manager.save_pack_overrides("hero", {"txt2img": {"steps": 5}})

    assert git(repos.live, "status", "--porcelain") == ""
    result = lu.preflight(
        lu.subprocess_git(repos.live),
        expected_sha=new,
        expected_origin=str(repos.origin),
        env_check=lambda _sha: (True, ""),
        signature_check=lambda _sha: ("", ""),
    )
    assert result.ok, result.reason
