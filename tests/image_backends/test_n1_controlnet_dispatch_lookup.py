"""N1 / W8: the Forge ControlNet dispatch check reads the registry's family evidence.

Before the repair ``validate_target`` resolved the model policy without a family lookup, so every ordinary
checkpoint had "no evidence" and ordered ControlNet units were refused at dispatch for models the compiler had
admitted (the integration test patched ``resolve_model_policy`` and hid it). This pins the real lookup seam.
"""

from __future__ import annotations

import pytest

import src.image_backends.forge_controlnet_units as units
from src.image_backends.forge_controlnet import OpenPoseDispatchError
from tests.pipeline.test_openpose_compile_210 import MYSTERY, OLD, SDXL, family_lookup


@pytest.fixture
def registry_lookup(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The names the dispatch check asked the registry about."""

    asked: list[str] = []

    class _Lookup:
        def __call__(self, name: str):
            asked.append(name)
            return family_lookup(name)

    monkeypatch.setattr(units, "RegistryFamilyLookup", _Lookup)
    return asked


def test_a_registry_verified_sdxl_checkpoint_passes_the_dispatch_check(registry_lookup) -> None:
    options = {"image": {"backend_id": "forge_webui"}}

    assert units.validate_target(SDXL, "forge_webui", options) is None  # a refusal raises
    assert SDXL in registry_lookup


def test_a_registry_sd1_checkpoint_is_still_refused(registry_lookup) -> None:
    with pytest.raises(OpenPoseDispatchError, match="Only SDXL checkpoints"):
        units.validate_target(OLD, "forge_webui", {"image": {"backend_id": "forge_webui"}})


def test_an_unclassified_checkpoint_is_not_refused_at_dispatch(registry_lookup) -> None:
    """N1b: the operator accepted the unclassified-family warning on Queue; dispatch never refuses for policy."""
    options = {"image": {"backend_id": "forge_webui"}}

    assert family_lookup(MYSTERY) is None  # the registry has no family for it
    assert units.validate_target(MYSTERY, "forge_webui", options) is None  # a refusal raises
    assert MYSTERY in registry_lookup


def test_a1111_is_still_refused_for_controlnet(registry_lookup) -> None:
    with pytest.raises(OpenPoseDispatchError, match="Forge"):
        units.validate_target(SDXL, "a1111_webui", {"image": {"backend_id": "a1111_webui"}})
