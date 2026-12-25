"""PHONE-MODEL-LIST-NO-FORGE: the phone's Create model picker does not depend on WebUI being up.

StableNew releases a starting WebUI when a ComfyUI job needs the GPU, so ``resources["models"]`` can stay empty all
session. The phone then offered only "As the PC has it". The list now falls back to the saved asset registry.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from src.app import site_phone_preview_host as host_module
from src.app.phone_control.run_pack import RunPackHandler, _named, descriptor_set
from src.app.site_media_files import SiteOutputError
from src.app.site_phone_preview_host import PhonePreviewHost
from src.assets import registry as registry_module
from src.assets.registry import AssetKind
from src.image_backends import model_backend_routing as routing


def _host(tmp_path: Path, models: list[object]) -> PhonePreviewHost:
    app = SimpleNamespace(
        _is_shutting_down=False,
        _ui_dispatch=lambda callback: callback(),
        app_state=SimpleNamespace(
            resources={"models": models, "vaes": [], "samplers": [], "schedulers": []}
        ),
    )
    return PhonePreviewHost(app, Mock(), tmp_path / "records.jsonl")


def _saved_registry(monkeypatch: pytest.MonkeyPatch, *files: str) -> None:
    records = [
        SimpleNamespace(locations=(SimpleNamespace(path=Path("models") / name),)) for name in files
    ]
    snapshot = SimpleNamespace(
        records_for=lambda kind: records if kind is AssetKind.CHECKPOINT else ()
    )
    monkeypatch.setattr(
        registry_module,
        "AssetRegistry",
        lambda *a, **k: SimpleNamespace(cached_snapshot=lambda: snapshot),
    )


def _choice_ids(resources: dict[str, Any]) -> list[str]:
    """The model names the phone form offers (its choice ids are opaque; ``_named`` maps them back)."""

    offered = {entry["id"] for entry in _model_entries(resources)}
    return [name for choice, name in _named(resources, "model").items() if choice in offered]


def _model_entries(resources: dict[str, Any]) -> list[dict[str, Any]]:
    section = descriptor_set(resources)
    model = next(item for item in section["settings"] if item["key"] == "model")
    return list(model["choices"])


@pytest.fixture(autouse=True)
def _no_own_backends(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(routing, "_OFFERS", (lambda: (),))


def test_forge_never_ready_used_to_leave_the_model_choices_empty(tmp_path: Path) -> None:
    """The reported cause: an empty live list gives an empty picker (no saved registry here)."""

    resources = {"models": [], "vaes": [], "samplers": [], "schedulers": []}
    assert _choice_ids(resources) == []


def test_empty_forge_list_falls_back_to_the_saved_checkpoints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _saved_registry(
        monkeypatch, "astral.safetensors", "juggernaut.safetensors", "astral.safetensors"
    )
    resources = _host(tmp_path, []).gateway_resources()
    ids = _choice_ids(resources)
    assert ids == ["astral.safetensors", "juggernaut.safetensors"]


def test_the_live_list_wins_when_forge_is_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _saved_registry(monkeypatch, "old_on_disk.safetensors")
    live = [SimpleNamespace(name="live.safetensors", display_name="live.safetensors")]
    assert _host(tmp_path, live).gateway_resources()["models"] == live


def test_an_unreadable_saved_registry_gives_no_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*a: Any, **k: Any) -> Any:
        raise OSError("cache unreadable")

    monkeypatch.setattr(registry_module, "AssetRegistry", broken)
    assert _host(tmp_path, []).gateway_resources()["models"] == []


def test_own_backend_models_are_kept_when_the_forge_list_is_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routing, "_OFFERS", (lambda: (("Klein (Comfy)", "klein.safetensors"),),))
    monkeypatch.setattr(host_module, "_saved_checkpoints", lambda: [])
    assert _choice_ids(_host(tmp_path, []).gateway_resources()) == ["klein.safetensors"]


def test_a_waiting_run_that_names_a_model_is_ready_without_forge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _saved_registry(monkeypatch, "astral.safetensors")
    host = _host(tmp_path, [])
    context = SimpleNamespace(host=host)
    request = SimpleNamespace(settings=(("model", "astral.safetensors"),))
    assert RunPackHandler().ready(context, request) is True


# -- a read on the UI thread while the app closes (the sync thread must not outlast the shutdown deadline) ---------


def _closing_host(tmp_path: Path, app: SimpleNamespace) -> PhonePreviewHost:
    return PhonePreviewHost(app, Mock(), tmp_path / "records.jsonl")


def test_a_read_asked_while_the_app_closes_is_refused_at_once(tmp_path):
    dispatched: list[object] = []
    app = SimpleNamespace(_is_shutting_down=True, _ui_dispatch=dispatched.append, packs=[])
    host = _closing_host(tmp_path, app)

    started = time.monotonic()
    with pytest.raises(SiteOutputError, match="app_shutting_down"):
        host.packs()

    assert time.monotonic() - started < 2.0  # not the eight seconds of an unanswered read
    assert dispatched == []


def test_a_read_that_waits_stops_waiting_when_the_app_starts_to_close(tmp_path):
    app = SimpleNamespace(_is_shutting_down=False, packs=[])

    def never_runs(
        _callback,
    ) -> None:  # the UI loop takes the callback, then the app closes before it runs
        app._is_shutting_down = True

    app._ui_dispatch = never_runs
    host = _closing_host(tmp_path, app)

    started = time.monotonic()
    with pytest.raises(SiteOutputError, match="app_shutting_down") as refused:
        host.packs()

    assert time.monotonic() - started < 2.0
    assert refused.value.__cause__ is None  # paint part reads a cause as a compiler's reason


def test_a_read_nobody_answers_still_gives_up_as_busy(tmp_path, monkeypatch):
    monkeypatch.setattr(host_module, "CAPTURE_TIMEOUT_SECONDS", 0.3)
    app = SimpleNamespace(_is_shutting_down=False, _ui_dispatch=lambda _callback: None, packs=[])

    with pytest.raises(SiteOutputError, match="preview_unavailable"):
        _closing_host(tmp_path, app).packs()


def test_a_read_answered_late_within_the_limit_is_returned(tmp_path):
    app = SimpleNamespace(_is_shutting_down=False, _packs_dir=tmp_path, packs=[])
    app._ui_dispatch = lambda callback: threading.Timer(0.3, callback).start()

    catalog = _closing_host(tmp_path, app).packs()

    assert catalog is not None
