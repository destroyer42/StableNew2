"""PR-IMG-117: FLUX.2 Klein 4B LoRA compatibility interpretation and v2 admission (pure, hermetic).

Real ``AssetRegistry`` records are built from tiny safetensors fixtures in temporary roots, so the SHA-256 identity
and the preserved header/sidecar metadata are exactly what production sees. No network, WebUI, model or GPU.
"""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path

import pytest

import src.image_backends.forge_klein_lora as lora_module
from src.assets import AssetKind, AssetRegistry
from src.image_backends.forge_klein_lora import (
    KleinLoraStatus,
    RegistryLoraResolver,
    classify_klein_lora,
    evaluate_klein_loras,
    extract_lora_tags,
    find_lora_record,
    is_klein_4b_value,
    is_other_flux_value,
    is_undecided_klein_value,
    observe_lora_consumption,
    unavailable_decision,
)


def _write_lora(root: Path, name: str, metadata: dict | None, *, sidecar: dict | None = None) -> Path:
    path = root / "models" / "Lora" / f"{name}.safetensors"
    path.parent.mkdir(parents=True, exist_ok=True)
    header = {"w": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}}
    if metadata is not None:
        header["__metadata__"] = metadata
    blob = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(blob)) + blob + name.encode()[:4].ljust(4, b"\0"))
    if sidecar is not None:
        path.with_suffix(".civitai.info").write_text(json.dumps(sidecar), encoding="utf-8")
    return path


def _record(tmp_path: Path, name: str, metadata: dict | None, **kwargs):
    path = _write_lora(tmp_path, name, metadata, **kwargs)
    registry = AssetRegistry(tmp_path, cache_path=tmp_path / "cache.json")
    snapshot = registry.refresh(kinds={AssetKind.LORA}).snapshot
    record, reason = find_lora_record(snapshot, name)
    assert record is not None, reason
    return record, path


KLEIN = {"ss_base_model_version": "flux2_klein_4b"}


# --- exact evidence tokens ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "flux2_klein_4b",
        "FLUX2_KLEIN_4B",
        " flux2_klein_4b ",
        "black-forest-labs/FLUX.2-klein-4B",
        "black-forest-labs/FLUX.2-klein-base-4B",
        "black-forest-labs\\FLUX.2-klein-4B",
        "Flux.2 Klein 4B",
        "flux2-klein-4b",
        "FLUX.2-klein-4B",
        "Flux 2 Klein 4b",
        "FLUX.2 Klein Base 4B",
        "flux2-klein-4b/lora",
    ],
)
def test_klein_4b_values_are_recognized_however_they_are_spelled(value: str) -> None:
    assert is_klein_4b_value(value)
    assert not is_undecided_klein_value(value)
    assert not is_other_flux_value(value)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "flux",
        "flux2",
        "flux2_klein_4b_extra",
        "xflux2_klein_4b",
        "my flux2_klein_4b lora",
        "flux2_klein_4",
        "klein",
        "FLUX.2 Klein",
        "flux2_klein_9b",
        "Flux.2 Klein 9B",
        "FLUX.2 [dev]",
        "Flux.2 D",
        "Flux.1 D",
        "sdxl",
        "FLUX.1-dev",
        "flux2_klein_4b,flux2_klein_9b",
    ],
)
def test_no_loose_substring_or_near_miss_is_klein_4b(value: str) -> None:
    assert not is_klein_4b_value(value)


@pytest.mark.parametrize(
    "value",
    [
        "flux2_klein_9b",
        "flux2_klein_base_9b",
        "black-forest-labs/FLUX.2-dev",
        "flux1_dev",
        "flux.1-dev",
        "flux_1",
        "Flux.2 Klein 9B",
        "FLUX.2 Klein Base 9B",
        "Flux.2 D",
        "Flux.1 D",
        "FLUX.1 [schnell]",
    ],
)
def test_explicit_other_flux_variants_are_recognized_but_never_klein_4b(value: str) -> None:
    assert is_other_flux_value(value)
    assert not is_klein_4b_value(value)


# --- classification from real registry records -------------------------------------------------


def test_explicit_embedded_klein_4b_evidence_is_compatible_and_reuses_the_registry_sha(tmp_path) -> None:
    record, path = _record(tmp_path, "klein-style", KLEIN)

    decision = classify_klein_lora("klein-style", record)

    assert decision.status is KleinLoraStatus.COMPATIBLE and decision.runnable
    assert decision.evidence_source == "embedded_metadata:ss_base_model_version"
    assert decision.evidence_raw_value == "flux2_klein_4b"
    assert decision.sha256 == hashlib.sha256(path.read_bytes()).hexdigest() == record.sha256
    assert "\\" not in json.dumps(decision.as_dict()) and str(tmp_path) not in json.dumps(decision.as_dict())


def test_explicit_sidecar_klein_4b_evidence_is_compatible(tmp_path) -> None:
    record, _ = _record(tmp_path, "sidecar-only", None, sidecar={"baseModel": "black-forest-labs/FLUX.2-klein-base-4B"})

    decision = classify_klein_lora("sidecar-only", record)

    assert decision.status is KleinLoraStatus.COMPATIBLE
    assert decision.evidence_source == "sidecar_metadata:baseModel"


@pytest.mark.parametrize(
    ("metadata", "expected"),
    [
        ({"ss_base_model_version": "sdxl_base_v1-0"}, KleinLoraStatus.INCOMPATIBLE),
        ({"ss_base_model_version": "sd_v1"}, KleinLoraStatus.INCOMPATIBLE),
        ({"ss_base_model_version": "sd_v2"}, KleinLoraStatus.INCOMPATIBLE),
        ({"modelspec.architecture": "stable-diffusion-v3"}, KleinLoraStatus.INCOMPATIBLE),
        ({"ss_base_model_version": "flux2_klein_9b"}, KleinLoraStatus.INCOMPATIBLE),
        ({"ss_base_model_version": "flux2_klein_4b", "modelspec.architecture": "stable-diffusion-xl-v1-base"},
         KleinLoraStatus.CONFLICTING),
        ({"ss_base_model_version": "flux2_klein_4b", "modelspec.base_model_version": "flux2_klein_9b"},
         KleinLoraStatus.CONFLICTING),
        ({"ss_base_model_version": "sdxl_base_v1-0", "modelspec.architecture": "stable-diffusion-v1"},
         KleinLoraStatus.CONFLICTING),
        ({"ss_base_model_version": "flux"}, KleinLoraStatus.UNVERIFIED),
        ({"ss_base_model_version": "Pony"}, KleinLoraStatus.UNVERIFIED),
        ({"software": "ai-toolkit"}, KleinLoraStatus.UNVERIFIED),
        (None, KleinLoraStatus.UNVERIFIED),
    ],
)
def test_classification_table(tmp_path, metadata, expected) -> None:
    record, _ = _record(tmp_path, "adapter", metadata)

    decision = classify_klein_lora("adapter", record)

    assert decision.status is expected
    assert decision.runnable is (expected is KleinLoraStatus.COMPATIBLE)


def test_klein_header_with_a_contradicting_sidecar_is_conflicting(tmp_path) -> None:
    record, _ = _record(tmp_path, "mixed", KLEIN, sidecar={"baseModel": "SDXL 1.0"})

    assert classify_klein_lora("mixed", record).status is KleinLoraStatus.CONFLICTING


def test_a_filename_or_generic_flux_alone_never_proves_klein(tmp_path) -> None:
    for name in ("flux2-klein-4b-lookalike", "flux-style"):
        record, _ = _record(tmp_path, name, None)
        decision = classify_klein_lora(name, record)
        assert decision.status is KleinLoraStatus.UNVERIFIED, name
        assert "does not say it was made for FLUX.2 Klein 4B" in decision.reason
        assert '"baseModel": "FLUX.2 Klein 4B"' in decision.reason  # what to do about it


def _with_layers(tmp_path: Path, width: int, label: str | None):
    """The record of a LoRA with one layer of each block kind, ``width`` inputs wide."""

    names = (
        "diffusion_model.double_blocks.0.img_attn.qkv.lora_A.weight",
        "diffusion_model.single_blocks.0.linear1.lora_A.weight",
    )
    size = width * 4
    header: dict = {
        name: {"dtype": "F32", "shape": [1, width], "data_offsets": [size * n, size * (n + 1)]}
        for n, name in enumerate(names)
    }
    if label is not None:
        header["__metadata__"] = {"ss_base_model_version": label}
    blob = json.dumps(header).encode()
    path = tmp_path / "models" / "Lora" / "adapter.safetensors"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(blob)) + blob + bytes(size * len(names)))
    registry = AssetRegistry(tmp_path, cache_path=tmp_path / "cache.json")
    record, reason = find_lora_record(registry.refresh(kinds={AssetKind.LORA}).snapshot, "adapter")
    assert record is not None, reason
    return record


@pytest.mark.parametrize(
    ("label", "width", "expected"),
    [
        ("flux2", 3072, KleinLoraStatus.COMPATIBLE),
        ("FLUX.2 Klein", 3072, KleinLoraStatus.COMPATIBLE),
        ("flux2", 4096, KleinLoraStatus.UNVERIFIED),  # Klein 9B
        ("flux2", 6144, KleinLoraStatus.UNVERIFIED),  # FLUX.2 [dev]
        ("flux", 3072, KleinLoraStatus.UNVERIFIED),  # FLUX.1 is as wide
        (None, 3072, KleinLoraStatus.UNVERIFIED),
        ("Flux.2 Klein 9B", 3072, KleinLoraStatus.INCOMPATIBLE),  # a named model is believed
    ],
)
def test_the_layer_width_settles_a_label_without_a_size(tmp_path, label, width, expected) -> None:
    decision = classify_klein_lora("adapter", _with_layers(tmp_path, width, label))

    assert decision.status is expected
    if decision.runnable:
        assert (decision.evidence_source, decision.evidence_raw_value) == (
            "file_header",
            "3072 wide",
        )


@pytest.mark.parametrize("label", ["flux2", "klein", "FLUX.2 Klein"])
def test_a_label_without_a_size_is_not_klein_4b_by_itself(tmp_path, label) -> None:
    record, _ = _record(tmp_path, "adapter", {"ss_base_model_version": label})

    assert classify_klein_lora("adapter", record).status is KleinLoraStatus.UNVERIFIED


@pytest.mark.parametrize("label", ["Flux.2 Klein 9B", "Flux.2 D", "Flux.1 D"])
def test_a_sidecar_that_names_another_flux_model_is_refused(tmp_path, label) -> None:
    record, _ = _record(tmp_path, "adapter", None, sidecar={"baseModel": label})

    assert classify_klein_lora("adapter", record).status is KleinLoraStatus.INCOMPATIBLE


def test_a_sidecar_with_a_spaced_label_is_compatible(tmp_path) -> None:
    record, _ = _record(tmp_path, "adapter", None, sidecar={"baseModel": "Flux.2 Klein 4B"})

    assert classify_klein_lora("adapter", record).runnable


def test_the_decision_never_rewrites_the_asset_metadata(tmp_path) -> None:
    record, path = _record(tmp_path, "untouched", {"software": "x"})
    before = path.read_bytes()

    classify_klein_lora("untouched", record)

    assert path.read_bytes() == before
    assert not path.with_suffix(".civitai.info").exists()


def test_forge_listing_a_name_is_not_compatibility_and_the_module_hashes_nothing() -> None:
    source = Path(lora_module.__file__).read_text(encoding="utf-8")

    assert "hashlib" not in source and "sha256(" not in source.replace("sha256: str", "")  # no second hashing authority
    assert "rglob" not in source and "os.walk" not in source  # no second LoRA scanner


# --- lookup ------------------------------------------------------------------------------------


def test_lookup_is_exact_and_missing_or_ambiguous_names_are_unverified(tmp_path) -> None:
    _write_lora(tmp_path, "alpha", KLEIN)
    sub = tmp_path / "models" / "Lora" / "sub"
    sub.mkdir(parents=True)
    other = _write_lora(tmp_path, "alpha-copy", {"ss_base_model_version": "sdxl_base_v1-0"})
    other.rename(sub / "alpha.safetensors")  # a distinct file also named "alpha" (different bytes)
    resolver = RegistryLoraResolver(AssetRegistry(tmp_path, cache_path=tmp_path / "c.json"))

    assert resolver("alp").status is KleinLoraStatus.UNVERIFIED  # no prefix matching
    assert "not found" in resolver("alp").reason
    ambiguous = resolver("alpha")
    assert ambiguous.status is KleinLoraStatus.UNVERIFIED and "more than one" in ambiguous.reason
    assert resolver("sub/alpha").status is KleinLoraStatus.INCOMPATIBLE  # unambiguous by relative path


def test_a_zimage_lora_is_asked_for_by_its_exact_file_name(tmp_path) -> None:
    """Forge looks a LoRA up by its exact file name, so another spelling would be left out of the picture."""

    path = _write_lora(tmp_path, "Alpha Two", {"ss_base_model_version": "zimage_turbo"})
    sub = path.parent / "sub"
    sub.mkdir()
    path.rename(sub / path.name)
    registry = AssetRegistry(tmp_path, cache_path=tmp_path / "c.json")
    resolver = RegistryLoraResolver(registry).for_rule(lora_module.ZIMAGE_TURBO_RULE)

    for name in ("alpha two", " Alpha Two", "sub/Alpha Two"):
        decision = resolver(name)
        assert decision.status is KleinLoraStatus.UNVERIFIED
        assert "must be written exactly as 'Alpha Two'" in decision.reason
    assert "must be written" not in resolver("Alpha Two").reason
    assert (
        "must be written" not in RegistryLoraResolver(registry)("alpha two").reason
    )  # Klein as before


def test_resolver_without_a_webui_root_cannot_identify_assets(monkeypatch) -> None:
    monkeypatch.delenv("STABLENEW_WEBUI_ROOT", raising=False)
    registry = AssetRegistry.__new__(AssetRegistry)
    registry.webui_root = None
    decision = RegistryLoraResolver(registry)("anything")

    assert decision.status is KleinLoraStatus.UNVERIFIED and "no local WebUI root" in decision.reason


# --- prompt tags and the v2 contract -----------------------------------------------------------


def test_extract_lora_tags_keeps_malformed_tags_visible() -> None:
    tags, malformed = extract_lora_tags(
        "a <lora:good:0.8> b <LORA:Other Name:1> <lora:noweight> <lora:bad:abc> <lora::1> <lora:nan:nan> <lyco:c:0.5>"
    )

    assert [(t.name, t.weight) for t in tags] == [("good", 0.8), ("Other Name", 1.0), ("c", 0.5)]
    assert malformed == ("<lora:noweight>", "<lora:bad:abc>", "<lora::1>", "<lora:nan:nan>")


def _ok(name: str):
    return lora_module.KleinLoraDecision(name, KleinLoraStatus.COMPATIBLE, "ok", "embedded_metadata:ss_base_model_version", "flux2_klein_4b", "ab" * 32)


def test_exactly_one_compatible_lora_is_admitted() -> None:
    problems, decisions, tags = evaluate_klein_loras(max_loras=1, prompt="x <lora:a:0.8>", resolver=_ok)

    assert problems == [] and [d.name for d in decisions] == ["a"] and tags[0].weight == 0.8


def test_no_lora_is_admitted_without_consulting_the_resolver() -> None:
    def boom(_name: str):
        raise AssertionError("not consulted")

    assert evaluate_klein_loras(max_loras=1, prompt="plain", resolver=boom)[0] == []


def test_two_loras_are_rejected_not_silently_dropped() -> None:
    problems, _, tags = evaluate_klein_loras(max_loras=1, prompt="<lora:a:0.8> <lora:b:0.5>", resolver=_ok)

    assert len(tags) == 2 and any("2 LoRAs" in p and "at most 1" in p for p in problems)


@pytest.mark.parametrize("weight", ["0", "-0.5", "2.5", "inf", "nan", "1e9"])
def test_out_of_range_or_non_finite_weights_are_rejected(weight: str) -> None:
    problems, _, _ = evaluate_klein_loras(max_loras=1, prompt=f"<lora:a:{weight}>", resolver=_ok)

    assert problems, weight


def test_unverified_incompatible_and_unavailable_adapters_are_rejected_with_an_explanation() -> None:
    for status in (KleinLoraStatus.UNVERIFIED, KleinLoraStatus.INCOMPATIBLE, KleinLoraStatus.CONFLICTING):
        problems, _, _ = evaluate_klein_loras(
            max_loras=1,
            prompt="<lora:a:0.8>",
            resolver=lambda n, status=status: lora_module.KleinLoraDecision(n, status, "why"),
        )
        assert any("not verified for FLUX.2 Klein 4B" in p and status.value in p for p in problems)
    problems, _, _ = evaluate_klein_loras(max_loras=1, prompt="<lora:a:0.8>", resolver=None)
    assert any("not verified" in p for p in problems)


def test_a_declared_lora_missing_from_the_prompt_and_strength_overrides_are_rejected() -> None:
    problems, _, _ = evaluate_klein_loras(
        max_loras=1, prompt="plain", declared=(("a", 0.8),), lora_strength_overrides=True, resolver=_ok
    )

    assert any("declared by the job but is not in the prompt" in p for p in problems)
    assert any("lora_strengths" in p for p in problems)
    assert evaluate_klein_loras(max_loras=1, prompt="<lora:a:0.8>", declared=(("A", 0.8),), resolver=_ok)[0] == []


def test_unavailable_decision_is_never_runnable() -> None:
    assert not unavailable_decision("a", "r").runnable


# --- consumption observation -------------------------------------------------------------------

LOADED = "2026-10-06 08:01:02,003 - lora - INFO - [LORA] Loaded flux2-klein-4b-lora-old-gods.safetensors for Flux2-UNet with 160 keys at weight 0.8 (skipped 0 keys) with on_the_fly = False"
MISMATCH = "2026-10-06 08:01:02,003 - lora - WARNING - [LORA] LoRA mismatch for Flux2: flux2-klein-4b-lora-old-gods.safetensors"


def test_consumption_is_true_only_on_forges_loaded_line_for_that_adapter() -> None:
    seen = observe_lora_consumption(["noise", LOADED], "flux2-klein-4b-lora-old-gods")
    assert seen["consumed"] is True and seen["keys"] == 160 and seen["weight"] == 0.8
    assert observe_lora_consumption([LOADED], "some-other-lora")["consumed"] is None
    assert observe_lora_consumption([], "x")["consumed"] is None


def test_a_mismatch_line_means_the_adapter_was_not_applied() -> None:
    seen = observe_lora_consumption([MISMATCH], "flux2-klein-4b-lora-old-gods")

    assert seen["consumed"] is False and "mismatch" in seen["line"].lower()


# --- SILENT-SETTINGS-LEFT: installed names that differ only in capitals are never guessed --------


@pytest.mark.parametrize("same_bytes", [True, False], ids=["copies", "different-files"])
@pytest.mark.parametrize("asked", ["MYSTYLE", " mystyle"])
def test_zimage_names_that_differ_only_in_capitals_are_refused_as_unclear(
    tmp_path, same_bytes, asked
):
    first = _write_lora(tmp_path, "MyStyle", {"ss_base_model_version": "zimage_turbo"})
    second = _write_lora(tmp_path, "other/myStyle", {"ss_base_model_version": "zimage_turbo"})
    if same_bytes:
        second.write_bytes(first.read_bytes())
    registry = AssetRegistry(tmp_path, cache_path=tmp_path / "cache.json")
    resolver = RegistryLoraResolver(registry, rule=lora_module.ZIMAGE_TURBO_RULE)

    decision = resolver(asked)

    assert not decision.runnable
    assert decision.reason == (
        f"'{asked.strip()}' is unclear: the installed names 'MyStyle' and 'myStyle' differ only in "
        "capitals, so rename one of the files"
    )
    record, _reason = resolver.record_for(asked)
    assert record is None or lora_module.forge_spelling(record, asked.strip()) is None


def test_zimage_exact_name_of_one_of_two_identical_copies_is_still_admitted(tmp_path):
    first = _write_lora(tmp_path, "MyStyle", {"ss_base_model_version": "zimage_turbo"})
    second = _write_lora(tmp_path, "other/myStyle", {"ss_base_model_version": "zimage_turbo"})
    second.write_bytes(first.read_bytes())
    registry = AssetRegistry(tmp_path, cache_path=tmp_path / "cache.json")
    resolver = RegistryLoraResolver(registry, rule=lora_module.ZIMAGE_TURBO_RULE)

    assert resolver("MyStyle").runnable
    assert resolver("myStyle").runnable
