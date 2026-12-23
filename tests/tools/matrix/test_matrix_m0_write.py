"""MATRIX-M0-WRITE: video weights and helper LoRAs are looked for where the app's ComfyUI looks.  Hermetic."""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.matrix import inventory as inv_mod
from tools.matrix import product
from tools.matrix.inventory import Inventory, load_inventory
from tools.matrix.probe import MISSING, REFUSED, RUNNABLE, run_probe
from tools.matrix.spec_loader import load_spec

pytestmark = pytest.mark.tool_nightly


@pytest.fixture(scope="module")
def spec():
    return load_spec()


def _touch(root: Path, folder: str, name: str) -> None:
    path = root / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")


def _comfy(monkeypatch, root: Path) -> Inventory:
    monkeypatch.setattr(inv_mod, "comfy_folders", lambda wanted: {k: [root / k] for k in wanted})
    return load_inventory(comfy_kinds=product.video_folder_kinds())


def _install(root: Path, workflow_id: str) -> None:
    (workflow,) = product.video_workflows([workflow_id])
    pinned = {name: folder for folder, name in workflow.pinned_files}
    for name in {*workflow.model_files, *pinned}:
        _touch(root, pinned.get(name, "clip_vision" if "clip_vision" in name else "vae"), name)


def _cells(spec, inventory):
    return {r.cell: r for r in run_probe(spec, inventory, {})}


def test_magref_is_found_in_comfys_own_folders(spec, monkeypatch, tmp_path):
    _install(tmp_path, "wan21_magref_i2v_v1")
    found = _cells(spec, _comfy(monkeypatch, tmp_path))["wan21.i2v"]
    assert (found.outcome, found.workflow_id) == (RUNNABLE, "wan21_magref_i2v_v1")


def test_a_file_in_the_wrong_folder_kind_is_missing_as_in_the_inbox(spec, monkeypatch, tmp_path):
    _install(tmp_path, "wan22_fun_control_5b_canny_i2v_v1")
    weights = next(p for p in (tmp_path / "diffusion_models").iterdir())
    _touch(tmp_path, "vae", weights.name)
    weights.unlink()
    out = _cells(spec, _comfy(monkeypatch, tmp_path))["wan22_5b.driver"]
    assert out.outcome == MISSING
    assert f"{weights.name} (models/diffusion_models)" in out.reason


def test_a_video_lora_cell_needs_both_halves_of_the_helper(spec, monkeypatch, tmp_path):
    _install(tmp_path, "wan22_i2v_a14b_4step_full_picture_v1")
    high, low = product.helper_lora_files()
    _touch(tmp_path, "loras", high)
    out = _cells(spec, _comfy(monkeypatch, tmp_path))["wan22_a14b.lora"]
    assert out.outcome == MISSING and low in out.reason and high not in out.reason
    _touch(tmp_path, "loras", low)
    cells = _cells(spec, _comfy(monkeypatch, tmp_path))
    assert cells["wan22_a14b.lora"].outcome == RUNNABLE
    assert cells["wan21.lora"].outcome == REFUSED  # its workflows take no helper


def test_a_lora_family_the_registry_does_not_know_is_said_so(spec):
    out = _cells(spec, Inventory())
    assert "asset registry has no LoRA family ideogram4" in out["ideogram4.lora"].reason
    assert "no installed LoRA reports family sdxl" in out["sdxl.lora"].reason


def test_unreadable_comfy_settings_become_a_note(monkeypatch):
    def broken(kinds):
        raise ValueError("no launch configuration is set")

    monkeypatch.setattr(inv_mod, "comfy_folders", broken)
    inventory = load_inventory(comfy_kinds=("vae",))
    assert inventory.comfy is None
    assert any("no launch configuration" in n for n in inventory.notes)
