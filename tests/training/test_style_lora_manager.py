from __future__ import annotations

import json
from pathlib import Path

from src.training.style_lora_manager import StyleLoRAManager


def _write_style_catalog(
    tmp_path: Path,
    *,
    file_path: Path | None,
    compatible_model_families: list[str] | None = None,
) -> Path:
    catalog_path = tmp_path / "style_loras.json"
    payload = {
        "styles": [
            {
                "style_id": "cinematic_grit",
                "display_name": "Cinematic Grit",
                "trigger_phrase": "cinematic grit lighting",
                "lora_name": "cinematic_grit_style",
                "weight": 0.7,
                "file_path": str(file_path) if file_path else None,
                "compatible_model_families": compatible_model_families or ["sdxl"],
            }
        ]
    }
    catalog_path.write_text(json.dumps(payload), encoding="utf-8")
    return catalog_path


def test_style_lora_manager_resolves_available_style_selection(tmp_path: Path) -> None:
    weight_path = tmp_path / "cinematic_grit_style.safetensors"
    weight_path.write_bytes(b"style")
    catalog_path = _write_style_catalog(tmp_path, file_path=weight_path)
    manager = StyleLoRAManager(catalog_path=catalog_path, webui_root=None)

    resolved = manager.resolve_selection(
        {"style_id": "cinematic_grit"}, base_model="juggernautXL.safetensors"
    )

    assert resolved is not None
    assert resolved.applied is True
    assert resolved.lora_name == "cinematic_grit_style"
    assert resolved.trigger_phrase == "cinematic grit lighting"
    assert resolved.weight == 0.7


def test_style_lora_manager_warns_when_weight_file_is_missing(tmp_path: Path) -> None:
    catalog_path = _write_style_catalog(tmp_path, file_path=tmp_path / "missing.safetensors")
    manager = StyleLoRAManager(catalog_path=catalog_path, webui_root=None)

    resolved = manager.resolve_selection(
        {"style_id": "cinematic_grit"}, base_model="juggernautXL.safetensors"
    )

    assert resolved is not None
    assert resolved.applied is False
    assert resolved.available is False
    assert "missing weight file" in str(resolved.warning)


def test_style_lora_manager_skips_incompatible_model_family(tmp_path: Path) -> None:
    weight_path = tmp_path / "cinematic_grit_style.safetensors"
    weight_path.write_bytes(b"style")
    catalog_path = _write_style_catalog(
        tmp_path,
        file_path=weight_path,
        compatible_model_families=["sdxl"],
    )
    manager = StyleLoRAManager(catalog_path=catalog_path, webui_root=None)

    resolved = manager.resolve_selection(
        {"style_id": "cinematic_grit"}, base_model="sd15_model.safetensors"
    )

    assert resolved is not None
    assert resolved.applied is False
    assert resolved.available is False
    assert "looks like sd15" in str(resolved.warning)


# --- MFP-C: family from the LoRA's own metadata (SDXL fit rule), never from file names ---

import struct  # noqa: E402

from src.assets import AssetRegistry  # noqa: E402
from src.image_backends.forge_klein_lora import RegistryLoraResolver  # noqa: E402
from src.image_backends.sdxl_lora_fit import SDXL_RULE  # noqa: E402


def _kohya(path: Path, metadata: dict[str, str] | None = None) -> None:
    header = json.dumps({"__metadata__": metadata or {}}).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"x")


def _meta_manager(
    tmp_path: Path, base: str | None, families: list[str] | None, *, name="cinematic_grit_style"
):
    lora_dir = tmp_path / "webui" / "models" / "Lora"
    if base is not None:
        _kohya(lora_dir / f"{name}.safetensors", {"ss_base_model_version": base})
    else:
        _kohya(lora_dir / f"{name}.safetensors")
    catalog = tmp_path / "style_loras.json"
    entry = {
        "style_id": "cinematic_grit",
        "display_name": "Cinematic Grit",
        "trigger_phrase": "t",
        "lora_name": name,
        "weight": 0.7,
        "file_path": str(lora_dir / f"{name}.safetensors"),
    }
    if families is not None:
        entry["compatible_model_families"] = families
    catalog.write_text(json.dumps({"styles": [entry]}), encoding="utf-8")
    registry = AssetRegistry(tmp_path / "webui", cache_path=tmp_path / "state" / "assets.json")
    return StyleLoRAManager(
        catalog_path=catalog,
        webui_root=None,
        family_resolver=RegistryLoraResolver(registry, rule=SDXL_RULE),
    )


def test_empty_catalog_family_comes_from_sdxl_metadata(tmp_path: Path) -> None:
    manager = _meta_manager(tmp_path, "sdxl_base_v1-0", [])
    resolved = manager.resolve_selection("cinematic_grit", base_model="x.safetensors")
    assert resolved is not None and resolved.applied
    assert resolved.compatible_model_families == ("sdxl",)
    assert resolved.warning is None


def test_metadata_family_skips_on_a_flux_checkpoint(tmp_path: Path) -> None:
    manager = _meta_manager(tmp_path, "sdxl_base_v1-0", [])
    resolved = manager.resolve_selection("cinematic_grit", base_model="flux1-dev.safetensors")
    assert resolved is not None and not resolved.applied and "targets sdxl" in str(resolved.warning)


def test_file_name_never_decides_the_family(tmp_path: Path) -> None:
    manager = _meta_manager(tmp_path, None, [], name="my_sdxl_xl_style")
    resolved = manager.resolve_selection("cinematic_grit", base_model="flux1-dev.safetensors")
    assert resolved is not None and resolved.applied
    assert resolved.compatible_model_families == ()


def test_hand_set_family_wins_and_a_metadata_conflict_only_warns(tmp_path: Path, caplog) -> None:
    manager = _meta_manager(tmp_path, "sdxl_base_v1-0", ["flux"])
    resolved = manager.resolve_selection("cinematic_grit", base_model="flux1-dev.safetensors")
    assert resolved is not None and resolved.applied
    assert resolved.compatible_model_families == ("flux",)
    assert "metadata says sdxl" in str(resolved.warning)


def test_hand_set_sdxl_with_other_family_metadata_warns_but_applies(tmp_path: Path) -> None:
    manager = _meta_manager(tmp_path, "sd_v1", ["sdxl"])
    resolved = manager.resolve_selection("cinematic_grit", base_model="juggernautXL.safetensors")
    assert resolved is not None and resolved.applied
    assert resolved.compatible_model_families == ("sdxl",)
    assert "metadata says otherwise" in str(resolved.warning)


def test_agreeing_metadata_adds_no_warning(tmp_path: Path) -> None:
    manager = _meta_manager(tmp_path, "sdxl_base_v1-0", ["sdxl"])
    resolved = manager.resolve_selection("cinematic_grit", base_model="juggernautXL.safetensors")
    assert resolved is not None and resolved.applied and resolved.warning is None
