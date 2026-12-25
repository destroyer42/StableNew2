"""PHONE-LEARNED-SLOW: what the phone's pack sections keep between builds, and that a change shows at the next one."""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from src.app.phone_control import pack_fit, sections_packs
from src.app.phone_control.sections_packs import build_sections, fit_section, visible_packs
from src.app.site_pack_catalog import SitePackCatalog
from src.assets import AssetKind, AssetRegistry
from src.image_backends.forge_klein_lora import RegistryLoraResolver
from src.utils.prompt_packs import discover_packs
from tests.app.test_phone_control_packs import ROWS, write_pack
from tests.app.test_phone_pack_fit import SDXL, ZIMAGE, resolve
from tests.image_backends.test_forge_klein_lora import _write_lora


@pytest.fixture(autouse=True)
def nothing_kept():
    for held in (sections_packs._KEPT, pack_fit._CACHE):
        held.clear()
    yield
    for held in (sections_packs._KEPT, pack_fit._CACHE):
        held.clear()


@pytest.fixture
def folder(tmp_path):
    made = tmp_path / "packs"
    made.mkdir()
    return made


def context(folder, models=()):
    return SimpleNamespace(
        app=None,
        host=SimpleNamespace(
            packs=lambda: SitePackCatalog(folder, discover_packs(folder)),
            gateway_resources=lambda: {"models": list(models)},
        ),
    )


def counted(monkeypatch, owner, name):
    calls = []
    real = getattr(owner, name)

    def counting(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, counting)
    return calls


def bodies(sections):
    return [(section.name, section.body, section.truncated) for section in sections]


def test_an_unchanged_pack_is_parsed_once_and_a_changed_one_shows_at_the_next_build(
    folder, monkeypatch
):
    path = write_pack(folder)
    write_pack(folder, name="meadow")
    parsed = counted(monkeypatch, sections_packs, "load_prompt_pack_document")
    source = context(folder)

    first = bodies(build_sections(source))
    assert len(parsed) == 2
    assert bodies(build_sections(source)) == first
    assert len(parsed) == 2

    # The same size and time as before: only the bytes tell.
    stat = path.stat()
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("golden light", "silver light"), encoding="utf-8")
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert path.stat().st_size == stat.st_size

    changed = bodies(build_sections(source))
    assert len(parsed) == 3
    assert "silver light" in str(changed) and "silver light" not in str(first)


def test_an_added_a_broken_and_a_removed_pack_show_at_the_next_build(folder):
    source = context(folder)
    path = write_pack(folder)
    assert len(visible_packs(source, kept=True)) == 1
    added = write_pack(folder, name="meadow")
    assert len(visible_packs(source, kept=True)) == 2
    path.write_text("{", encoding="utf-8")
    assert [pack.label for pack in visible_packs(source, kept=True)] == ["meadow"]
    added.unlink()
    assert visible_packs(source, kept=True) == []
    write_pack(folder)
    assert [pack.label for pack in visible_packs(source, kept=True)] == ["forest"]


def test_the_matrix_limit_of_the_pc_shows_at_the_next_build(folder):
    write_pack(folder)
    source = context(folder)
    limit = {"randomization_enabled": True, "max_variants": 3}
    assert visible_packs(source, kept=True)[0].limit_hint == 0
    source.app = SimpleNamespace(_build_randomizer_metadata=lambda: limit)
    [pack] = visible_packs(source, kept=True)
    assert pack.limit_hint == visible_packs(source)[0].limit_hint == 3


def test_marks_are_worked_out_once_and_again_for_a_changed_pack_or_checkpoint(folder, monkeypatch):
    path = write_pack(folder)
    monkeypatch.setattr(pack_fit, "_resolve", resolve)
    monkeypatch.setattr(pack_fit, "_resolver", lambda: None)
    monkeypatch.setattr(pack_fit, "_negatives", lambda _context: {})
    worked = counted(monkeypatch, pack_fit, "pack_model_fit")
    models = [SDXL]
    source = context(folder, models)
    source.host.gateway_resources = lambda: {"models": list(models)}

    first = fit_section(source, sizes=True).body
    assert fit_section(source, sizes=True).body == first
    assert len(worked) == 1

    models.append(ZIMAGE)
    assert len(fit_section(source, sizes=True).body["models"]) == 2
    assert len(worked) == 2

    path.write_text(path.read_text(encoding="utf-8").replace("golden", "silver"), encoding="utf-8")
    changed = fit_section(source, sizes=True).body
    assert len(worked) == 4
    assert changed["packs"][0]["digest"] != first["packs"][0]["digest"]


def test_another_checkpoint_of_the_same_policy_is_a_new_answer(folder, monkeypatch):
    write_pack(folder)
    [pack] = visible_packs(context(folder), kept=True)
    worked = counted(monkeypatch, pack_fit, "pack_model_fit")
    policy = resolve(SDXL)
    for name in (SDXL, SDXL, "another.safetensors"):
        pack_fit.pack_fits(pack, [(policy.family, policy, name)], "forge_webui", None)
    assert len(worked) == 2


def test_a_changed_lora_shows_at_the_next_build(folder, tmp_path):
    """The kept marks used to hold until the app was started again."""

    write_pack(folder, rows=ROWS[1:2])
    [pack] = visible_packs(context(folder), kept=True)
    cache = tmp_path / "cache.json"
    policy = resolve(ZIMAGE)

    def seen():
        """As a build does: a new resolver over the registry's saved state."""

        resolver = RegistryLoraResolver(AssetRegistry(tmp_path, cache_path=cache), cache_only=True)
        found = pack_fit.pack_fits(pack, [(policy.family, policy, ZIMAGE)], "forge_webui", resolver)
        return found, dict(pack_fit._CACHE)

    AssetRegistry(tmp_path, cache_path=cache).refresh(kinds={AssetKind.LORA})
    without, _ = seen()
    again, kept = seen()
    assert again == without and len(kept) == 1
    assert "lora" in str(without).lower()

    _write_lora(tmp_path, "detail_tweaker", {"ss_base_model_version": "zimage_turbo"})
    AssetRegistry(tmp_path, cache_path=cache).refresh(kinds={AssetKind.LORA})
    with_lora, _ = seen()
    assert with_lora != without
