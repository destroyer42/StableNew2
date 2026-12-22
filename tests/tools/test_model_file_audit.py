"""MODEL-AUDIT: the read-only per-model file audit (``tools/diagnostics/model_file_audit.py``) on temporary trees."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tools.diagnostics import model_file_audit as audit

pytestmark = pytest.mark.tool_nightly

BYTES = b"weights"
DIGEST = hashlib.sha256(BYTES).hexdigest()


def _need(name: str = "m.safetensors", **changes: object) -> audit.Need:
    values = {
        "kind": "image",
        "model": "Model A",
        "role": "vae",
        "filename": name,
        "place": ("forge", "VAE"),
        "size": len(BYTES),
        "sha256": DIGEST,
    }
    values.update(changes)
    return audit.Need(**values)  # type: ignore[arg-type]


def test_a_file_in_the_first_root_with_the_pinned_size_is_present(tmp_path: Path) -> None:
    (tmp_path / "m.safetensors").write_bytes(BYTES)
    found = audit.check_need(_need(), [tmp_path])
    assert found.status == audit.PRESENT and found.path == str(tmp_path / "m.safetensors")


def test_a_missing_file_names_every_root_that_was_searched(tmp_path: Path) -> None:
    roots = [tmp_path / "a", tmp_path / "b"]
    found = audit.check_need(_need(), roots)
    assert found.status == audit.MISSING and found.roots == tuple(str(r) for r in roots)


def test_a_wrong_size_is_a_size_mismatch_and_a_later_root_can_still_satisfy_it(
    tmp_path: Path,
) -> None:
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    (tmp_path / "a" / "m.safetensors").write_bytes(b"x")
    assert audit.check_need(_need(), [tmp_path / "a"]).status == audit.SIZE_MISMATCH
    (tmp_path / "b" / "m.safetensors").write_bytes(BYTES)
    assert audit.check_need(_need(), [tmp_path / "a", tmp_path / "b"]).status == audit.PRESENT


def test_the_hash_is_only_read_when_asked_and_a_mismatch_is_reported(tmp_path: Path) -> None:
    (tmp_path / "m.safetensors").write_bytes(BYTES)
    calls: list[Path] = []

    def hasher(path: Path) -> str:
        calls.append(path)
        return "0" * 64

    assert audit.check_need(_need(), [tmp_path], hasher=hasher).status == audit.PRESENT
    assert calls == []
    wrong = audit.check_need(_need(), [tmp_path], verify_hash=True, hasher=hasher)
    assert wrong.status == audit.HASH_MISMATCH and "differs" in wrong.note
    assert audit.check_need(_need(), [tmp_path], verify_hash=True).status == audit.HASH_OK


def test_a_file_without_a_pin_is_present_with_a_note(tmp_path: Path) -> None:
    (tmp_path / "m.safetensors").write_bytes(BYTES)
    found = audit.check_need(_need(size=None, sha256=None), [tmp_path], verify_hash=True)
    assert found.status == audit.PRESENT and found.note == "no size pin"


def test_the_audit_reports_per_model_and_marks_unknown_roots_not_checked(tmp_path: Path) -> None:
    (tmp_path / "models" / "VAE").mkdir(parents=True)
    (tmp_path / "models" / "VAE" / "m.safetensors").write_bytes(BYTES)
    needs = [
        _need(),
        _need("gone.safetensors", role="text encoder"),
        _need("c.safetensors", model="Model B", place=("comfy", "vae")),
    ]
    result = audit.audit(webui_root=tmp_path, comfy=None, hf_cache=None, needs_override=needs)

    rows = {row["model"]: row for row in audit.per_model(result)}
    assert rows["Model A"]["verdict"] == "INCOMPLETE"
    assert [f["status"] for f in rows["Model A"]["files"]] == [audit.PRESENT, audit.MISSING]
    assert rows["Model B"]["files"][0]["status"] == audit.NOT_CHECKED
    assert any("Model B" in note for note in result.unchecked)
    text = audit.markdown(result)
    assert "| Model A | vae | `m.safetensors` | present |" in text and "## Not checked" in text


def test_the_report_never_writes_beside_the_models(tmp_path: Path) -> None:
    (tmp_path / "models" / "VAE").mkdir(parents=True)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    audit.audit(webui_root=tmp_path, comfy=None, hf_cache=None, needs_override=[_need()])
    assert sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")) == before


def test_the_real_profile_needs_cover_every_role_the_owner_asked_for() -> None:
    forge = audit.forge_needs()
    roles = {need.role for need in forge}
    assert {"diffusion model", "text encoder", "vae", "lora (pinned)"} <= roles
    assert any(need.model.startswith("FLUX.2 Klein") for need in forge)
    assert any("Z-Image" in need.model for need in forge)
    qwen = audit.qwen_needs()
    assert {"Qwen-Image 2.1 int8 (Comfy)", "Qwen-Image 2.1 Turbo int8 (Comfy)"} <= {
        n.model for n in qwen
    }
    assert all(need.role != "vae" for need in qwen if need.model.startswith("Qwen-Image 20B"))
    assert {n.role for n in audit.ideogram_needs()} >= {"diffusion model", "text encoder", "vae"}


def test_native_svd_models_are_reported_from_the_local_cache_only(monkeypatch) -> None:
    from src.video import svd_models

    monkeypatch.setattr(
        svd_models,
        "is_svd_model_cached",
        lambda model_id, **_: model_id.endswith("img2vid-xt"),
    )
    found = {f.need.filename: f for f in audit.svd_findings()}
    assert found["stabilityai/stable-video-diffusion-img2vid-xt"].status == audit.PRESENT
    missing = found["stabilityai/stable-video-diffusion-img2vid"]
    assert missing.status == audit.MISSING and "downloaded on first use" in missing.note
