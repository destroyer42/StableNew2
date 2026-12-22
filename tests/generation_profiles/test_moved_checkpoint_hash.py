"""A moved or new checkpoint keeps its verified recipe, or says plainly that it has no verified hash."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.api.webui_resource_service import WebUIResourceService
from src.api.webui_resources import WebUIResource, WebUIResourceType
from src.assets import AssetKind, AssetRegistry
from src.generation_profiles.identity import ModelIdentityResolver, RegistryShaLookup
from src.generation_profiles.service import GenerationProfileService
from src.generation_profiles.store import GenerationProfileStore
from src.image_backends import model_policy_warnings as mpw
from src.image_backends.model_policy import RegistryFamilyLookup
from src.learning.compatibility_probe import RECIPES
from src.pipeline.policy_warnings import CODE_IMAGE_MODEL_HASH_MISSING
from tests.assets.checkpoint_fixtures import tensor_checkpoint

TURBO = {"modelspec.architecture": "sdxl-turbo"}
NAME = "example.safetensors"


@pytest.fixture
def library(tmp_path):
    models = tmp_path / "models" / "Stable-diffusion"
    return models, AssetRegistry(tmp_path, cache_path=tmp_path / "assets.json")


@pytest.fixture(autouse=True)
def _no_shown_warnings():
    mpw.publish_shown_warnings({})
    yield
    mpw.publish_shown_warnings({})


def _service(registry, tmp_path):
    resolver = ModelIdentityResolver(
        family_lookup=RegistryFamilyLookup(registry), sha_lookup=RegistryShaLookup(registry)
    )
    return GenerationProfileService(GenerationProfileStore(tmp_path / "profiles"), resolver)


def _move(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    return source.rename(target)


def test_a_stale_record_of_a_missing_file_does_not_block_the_present_one(library, tmp_path):
    models, registry = library
    old = tensor_checkpoint(models / "old" / NAME, metadata={**TURBO, "note": "older bytes"})
    registry.refresh(checkpoint_paths=[old])
    old.unlink()
    new = tensor_checkpoint(models / "new" / NAME, metadata=TURBO)
    registry.refresh(checkpoint_paths=[new])  # adds the new file; the old record stays

    paths = {
        location.path
        for record in registry.cached_snapshot().records_for(AssetKind.CHECKPOINT)
        for location in record.locations
    }
    assert len(paths) == 2
    assert RegistryShaLookup(registry)(NAME) == registry.verified_sha256(new)
    plan, _profile = _service(registry, tmp_path).plan_for_model(NAME, {})
    assert plan.changes == RECIPES["sdxl_turbo"].settings
    assert "no verified hash" not in plan.message


def test_two_present_files_with_different_bytes_still_give_no_hash(library):
    models, registry = library
    one = tensor_checkpoint(models / "one" / NAME, metadata=TURBO)
    two = tensor_checkpoint(models / "two" / NAME, metadata={**TURBO, "note": "other bytes"})
    registry.refresh(checkpoint_paths=[one, two])
    assert registry.verified_sha256(one) != registry.verified_sha256(two)
    assert RegistryShaLookup(registry)(NAME) is None


def test_a_present_file_that_changed_since_it_was_hashed_still_gives_no_hash(library):
    models, registry = library
    one = tensor_checkpoint(models / "one" / NAME, metadata=TURBO)
    two = tensor_checkpoint(models / "two" / NAME, metadata=TURBO)
    registry.refresh(checkpoint_paths=[one, two])
    assert RegistryShaLookup(registry)(NAME)
    tensor_checkpoint(two, metadata={**TURBO, "note": "changed"})
    assert RegistryShaLookup(registry)(NAME) is None


def test_an_unreadable_location_counts_as_present(library, monkeypatch):
    models, registry = library
    one = tensor_checkpoint(models / "one" / NAME, metadata=TURBO)
    two = tensor_checkpoint(models / "two" / NAME, metadata=TURBO)
    registry.refresh(checkpoint_paths=[one, two])
    real = type(two).stat

    def stat(self, **kwargs):
        if self == two:
            raise PermissionError("locked")
        return real(self, **kwargs)

    monkeypatch.setattr(type(two), "stat", stat)
    assert RegistryShaLookup(registry)(NAME) is None


def test_general_settings_for_a_moved_file_say_that_its_hash_is_missing(library, tmp_path):
    models, registry = library
    old = tensor_checkpoint(models / "old" / NAME, metadata=TURBO)
    registry.refresh(checkpoint_paths=[old])
    service = _service(registry, tmp_path)
    assert "no verified hash" not in service.plan_for_model(NAME, {})[0].message

    new = _move(old, models / "new" / NAME)
    plan, _state = service.on_model_changed(NAME, {})
    assert plan.changes != RECIPES["sdxl_turbo"].settings
    assert f"{NAME} has no verified hash." in plan.message
    assert "Verify Selected" in plan.message

    registry.refresh(checkpoint_paths=[new])
    plan, _state = service.on_model_changed(NAME, {})
    assert plan.changes == RECIPES["sdxl_turbo"].settings
    assert "no verified hash" not in plan.message


def _refresh_model_list(root, registry, monkeypatch, *paths):
    monkeypatch.setattr("src.api.webui_resource_service.AssetRegistry", lambda _root: registry)
    entries = [
        WebUIResource(WebUIResourceType.MODEL, path.name, path.name, raw={"path": str(path)})
        for path in paths
    ]
    service = WebUIResourceService(client=None, webui_root=str(root))
    return service._classify_pickers(lambda: entries, vae=False)


def test_the_model_list_warns_for_a_moved_or_new_file_without_hashing_it(
    library, tmp_path, monkeypatch
):
    models, registry = library
    known = tensor_checkpoint(models / "known.safetensors")
    old = tensor_checkpoint(models / "old" / NAME, metadata=TURBO)
    registry.refresh(checkpoint_paths=[known, old])
    new = _move(old, models / "new" / NAME)
    cache = registry.cache_path.read_bytes()
    monkeypatch.setattr(registry, "refresh", lambda **_: pytest.fail("must not hash"))

    entries = _refresh_model_list(tmp_path, registry, monkeypatch, known, new)

    # The model runs, so the picker does not label it unqualified or unsupported.
    assert all(not entry.picker.refusal for entry in entries)
    assert registry.cache_path.read_bytes() == cache
    assert mpw.shown_warning_for(known.name) is None
    # The packs x models batch and Queue read the warning from the compiled job.
    record = SimpleNamespace(base_model=NAME, stage_chain=())
    (warning,) = mpw.shown_model_warnings(record)
    assert warning.code == CODE_IMAGE_MODEL_HASH_MISSING


def test_the_model_list_warning_ends_once_the_file_is_verified(library, tmp_path, monkeypatch):
    models, registry = library
    path = tensor_checkpoint(models / NAME, metadata=TURBO)
    _refresh_model_list(tmp_path, registry, monkeypatch, path)
    assert mpw.shown_warning_for(NAME) is not None
    registry.refresh(checkpoint_paths=[path])
    _refresh_model_list(tmp_path, registry, monkeypatch, path)
    assert mpw.shown_warning_for(NAME) is None
