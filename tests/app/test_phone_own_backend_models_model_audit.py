"""MODEL-AUDIT: the phone's Create form lists the models that run on their own backend (Ideogram 4, Qwen-Image).

The desktop picker appends ``offered_backend_models()`` to the WebUI checkpoints. The phone's Create settings read only
the WebUI list, so Ideogram 4 and the Qwen-Image 2.1 entries were missing from the phone. They are txt2img-only, so the
another-model rework choices (``gateway_models``) still list WebUI checkpoints only.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.app import site_phone_preview_host as host_module
from src.app.phone_control.run_pack import _named
from src.app.site_phone_preview_host import PhonePreviewHost
from src.image_backends import model_backend_routing as routing
from src.image_backends.diffusers_ideogram4_profile import IDEOGRAM4_PROFILE_LATEST as IDEOGRAM
from src.pipeline.site_create_settings import option_names, validate_settings

JUGG = "juggernautXL.safetensors"
QWEN_21 = ("Qwen-Image 2.1 int8 (Comfy)", "qwen_image_2.1_int8_convrot.safetensors")


def _host(tmp_path: Path, models: list[object]) -> PhonePreviewHost:
    app = SimpleNamespace(
        _is_shutting_down=False,
        _ui_dispatch=lambda callback: callback(),
        app_state=SimpleNamespace(
            resources={"models": models, "vaes": [], "samplers": [], "schedulers": []}
        ),
    )
    return PhonePreviewHost(app, Mock(), tmp_path / "records.jsonl")


@pytest.fixture
def offered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        routing,
        "_OFFERS",
        (lambda: ((IDEOGRAM.display_name, IDEOGRAM.model_name), QWEN_21),),
    )


@pytest.mark.usefixtures("offered")
def test_the_phone_create_form_offers_ideogram_and_qwen_beside_the_checkpoints(
    tmp_path: Path,
) -> None:
    resources = _host(tmp_path, [SimpleNamespace(name=JUGG, display_name=JUGG)]).gateway_resources()

    names = option_names(resources, "model")
    assert JUGG in names and IDEOGRAM.model_name in names and QWEN_21[1] in names
    choices = _named(resources, "model")
    assert IDEOGRAM.model_name in choices.values() and QWEN_21[1] in choices.values()
    # A model picked on the phone passes the same validation as a checkpoint.
    assert validate_settings({"model": IDEOGRAM.model_name}, resources) == {
        "model": IDEOGRAM.model_name
    }


@pytest.mark.usefixtures("offered")
def test_the_another_model_rework_choices_stay_webui_checkpoints_only(tmp_path: Path) -> None:
    host = _host(tmp_path, [SimpleNamespace(name=JUGG, display_name=JUGG)])
    assert host.gateway_models() == (JUGG,)


@pytest.mark.usefixtures("offered")
def test_a_backend_that_has_listed_nothing_still_lists_the_own_backend_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(host_module, "_saved_checkpoints", lambda: [])
    resources = _host(tmp_path, []).gateway_resources()
    assert [str(entry.name) for entry in resources["models"]] == [
        IDEOGRAM.model_name,
        QWEN_21[1],
    ]


def test_nothing_is_added_when_no_own_backend_model_is_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routing, "_OFFERS", (lambda: (),))
    entries = [SimpleNamespace(name=JUGG, display_name=JUGG)]
    assert _host(tmp_path, entries).gateway_resources()["models"] == entries


def test_an_offered_model_the_backend_also_lists_is_not_duplicated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        routing, "_OFFERS", (lambda: ((IDEOGRAM.display_name, IDEOGRAM.model_name),),)
    )
    entries = [SimpleNamespace(name=IDEOGRAM.model_name, display_name=IDEOGRAM.model_name)]
    assert len(_host(tmp_path, entries).gateway_resources()["models"]) == 1
