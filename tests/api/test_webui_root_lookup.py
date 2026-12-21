"""The WebUI folder is found the same way everywhere: argument, environment, configured root."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.api.webui_resource_service import WebUIResourceService
from src.assets.registry import AssetRegistry
from src.config import app_config
from src.config.webui_root import resolve_webui_root
from src.services.model_file_health import collect_model_file_health

NAME = "zImageTurboQuantized_fp8ScaledE4m3fnKJ.safetensors"


@pytest.fixture
def configured(tmp_path, monkeypatch):
    root = tmp_path / "configured-webui"
    (root / "models").mkdir(parents=True)
    monkeypatch.delenv("STABLENEW_WEBUI_ROOT", raising=False)
    monkeypatch.setattr(app_config, "STABLENEW_WEBUI_ROOT", str(root))
    return root


def test_order_is_argument_then_environment_then_configured(configured, tmp_path, monkeypatch):
    assert resolve_webui_root() == configured
    monkeypatch.setenv("STABLENEW_WEBUI_ROOT", str(tmp_path / "env"))
    assert resolve_webui_root() == tmp_path / "env"
    assert resolve_webui_root(tmp_path / "arg") == tmp_path / "arg"


def test_nothing_configured_gives_none(monkeypatch):
    monkeypatch.delenv("STABLENEW_WEBUI_ROOT", raising=False)
    monkeypatch.setattr(app_config, "STABLENEW_WEBUI_ROOT", "")
    assert resolve_webui_root() is None


def test_resource_service_and_registry_use_the_configured_root(configured):
    assert WebUIResourceService(client=None).root_path == configured
    assert AssetRegistry().webui_root == configured


def test_resource_service_without_any_root_does_not_crash(monkeypatch):
    monkeypatch.delenv("STABLENEW_WEBUI_ROOT", raising=False)
    monkeypatch.setattr(app_config, "STABLENEW_WEBUI_ROOT", "")
    service = WebUIResourceService(client=None)
    assert not (service.root_path / "models").exists()
    entry = SimpleNamespace(name=NAME, picker=None)
    health = collect_model_file_health([entry], None)
    assert any(NAME in line for line in health.unchecked)


def test_health_checks_z_image_in_the_configured_root(configured):
    service = WebUIResourceService(client=None)
    entry = SimpleNamespace(name=NAME, picker=None)
    health = collect_model_file_health([entry], service.root_path)
    assert not any(NAME in line for line in health.unchecked)
    text = " ".join(p for item in health.entries for p in item.problems)
    assert str(configured) in text


def _flux_models(configured):
    from src.image_backends.forge_flux1_profile import FLUX1_DEV_PROFILE_V1
    from tests.assets.flux_fixtures_130 import flux1_table, write_gguf

    checkpoint_dir = configured / "models" / "Stable-diffusion"
    checkpoint_dir.mkdir(parents=True)
    flux = write_gguf(checkpoint_dir / "flux1-dev-test.gguf", flux1_table())

    class Client:
        def get_models(self):
            return [{"model_name": flux.name, "filename": str(flux)}]

    # No webui_root argument: the folder comes from the configured root.
    service = WebUIResourceService(client=Client())
    return FLUX1_DEV_PROFILE_V1, flux, service


def _put_modules(configured, profile, skip=None):
    for asset in profile.modules:
        if asset.filename == skip:
            continue
        folder = configured / "models" / asset.models_subdir
        folder.mkdir(parents=True, exist_ok=True)
        (folder / asset.filename).write_bytes(b"x")


def test_flux1_with_all_module_files_in_the_configured_root_has_no_missing_file_block(configured):
    profile, flux, service = _flux_models(configured)
    _put_modules(configured, profile)
    picker = {e.name: e.picker for e in service.refresh_all()["models"]}[flux.name]
    assert "needs" not in (picker.refusal or "")
    assert "is missing" not in (picker.refusal or "")


def test_flux1_missing_one_module_names_that_file_and_the_full_folder(configured):
    profile, flux, service = _flux_models(configured)
    missing = profile.modules[0]
    _put_modules(configured, profile, skip=missing.filename)
    picker = {e.name: e.picker for e in service.refresh_all()["models"]}[flux.name]
    assert missing.filename in picker.refusal
    assert str(configured / "models" / missing.models_subdir) in picker.refusal
