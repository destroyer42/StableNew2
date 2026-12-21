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
