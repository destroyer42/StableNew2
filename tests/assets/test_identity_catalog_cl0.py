"""CL-0: the identity entries of the curated catalog agree with the product pins, and readiness reports them honestly.

Hermetic: the projection is fed hand-built evidence (``InstalledEvidence``) carrying the real digests, so no multi-gigabyte
file exists; the Forge-data collector is exercised with a tiny catalog and a tiny file.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from src.assets import controlnet_identity as ident
from src.assets.controlnet_identity import IDENTITY_ADMITTED_SHA256, IDENTITY_MODELS
from src.assets.resource_catalog import CatalogError, load_catalog, parse_catalog
from src.assets.resource_readiness import (
    BASIS_REFRESH,
    INCOMPLETE,
    MISMATCH,
    MISSING,
    UNSUPPORTED,
    VERIFIED,
    InstalledEvidence,
    InstalledFile,
    build_report,
    collect_installed_evidence,
)
from tests.assets.readiness_fixtures_130 import make_catalog, make_registry, resource, variant

CATALOG = load_catalog()
IDENTITY = {item.id: item for item in CATALOG.resources if item.id.startswith("identity-")}
ROOT_OF = {
    ident.ROOT_CONTROLNET_DIR: "controlnet",
    ident.ROOT_FORGE_PREPROCESSOR: "forge_data",
    ident.ROOT_FORGE_INSIGHTFACE: "forge_data",
}


def catalog_files() -> dict[tuple[str, str], tuple[str, int, dict | None]]:
    """``(placement dir, file name) -> (sha256, size, converted_from)`` over every identity resource."""

    found = {}
    for item in IDENTITY.values():
        for spec in item.files:
            for entry in spec.variants:
                found[(item.placement_directory, entry.suggested_filename)] = (
                    entry.sha256,
                    entry.size_bytes,
                    entry.converted_from,
                )
    return found


def pin_location(pinned: ident.PinnedFile) -> tuple[str, str]:
    """Where the catalog places a pinned file: ``(directory, file name)``."""

    if pinned.root == ident.ROOT_CONTROLNET_DIR:
        return "", pinned.relative
    directory, _, name = pinned.relative.rpartition("/")
    if pinned.root == ident.ROOT_FORGE_PREPROCESSOR:
        return "ControlNetPreprocessor", name
    return f"insightface/models/{directory}", name


def test_every_product_pin_is_in_the_catalog_with_the_same_bytes_and_nothing_else_is() -> None:
    listed = catalog_files()
    pinned = {pin_location(p): p for model in IDENTITY_MODELS.values() for p in model.files}
    assert set(listed) == set(pinned)
    for slot, pin in pinned.items():
        sha, size, converted = listed[slot]
        assert (sha, size) == (pin.sha256, pin.size), slot
        if pin.upstream_sha256:
            assert converted is not None and converted["upstream_sha256"] == pin.upstream_sha256, (
                slot
            )
            assert converted["upstream_size"] == pin.upstream_size and converted[
                "upstream_path"
            ].endswith(".bin")
            assert "never loaded" in converted["method"]
        else:
            assert converted is None
    admitted = {sha for sha, _size, _conv in listed.values()}
    assert admitted == IDENTITY_ADMITTED_SHA256


def test_each_resource_records_a_pinned_source_revision_and_the_owners_licence_acceptance() -> None:
    assert len(IDENTITY) == 7
    for item in IDENTITY.values():
        assert item.source["revision_status"] == "pinned" and item.source["revision"]
        assert item.source["verified_on"] == "2026-12-06"
        assert item.placement_root in ("controlnet", "forge_data")
    for rid in (
        "identity-ip-adapter-faceid-plusv2-sdxl",
        "identity-insightface-buffalo-l",
        "identity-insightface-antelopev2",
    ):
        assert "OD-L6" in IDENTITY[rid].source["license"]["note"]
    assert IDENTITY["identity-ip-adapter-plus-face-sdxl"].source["license"]["spdx"] == "Apache-2.0"
    # The catalogued names are safetensors/onnx only: no pickle is ever offered for use.
    assert all(name.endswith((".safetensors", ".onnx")) for _dir, name in catalog_files())


def installed(*, only: set[str] | None = None) -> InstalledEvidence:
    """Evidence as a refresh over a fully pre-staged machine would produce it (real digests, no real files)."""

    files = []
    for item in IDENTITY.values():
        for spec in item.files:
            for entry in spec.variants:
                root = item.placement_root
                relative = (
                    f"{item.placement_directory}/{entry.suggested_filename}"
                    if item.placement_directory
                    else entry.suggested_filename
                )
                if only is None or item.id in only:
                    files.append(InstalledFile(root, relative, entry.size_bytes or 0, entry.sha256))
    return InstalledEvidence(tuple(files), BASIS_REFRESH, True)


def report_for(evidence: InstalledEvidence) -> dict:
    return {item["id"]: item for item in build_report(CATALOG, evidence)["resources"]}


def test_a_fully_staged_machine_reports_every_identity_resource_verified_and_usable() -> None:
    report = report_for(installed())
    for rid in IDENTITY:
        assert report[rid]["status"] == VERIFIED and report[rid]["ready_for_use"] is True, rid
    assert report["identity-ip-adapter-faceid-plusv2-sdxl"]["files"][0]["expected"][0][
        "converted_from"
    ]["upstream_sha256"].startswith("c6945d82")


def test_the_registry_blind_forge_data_root_is_incomplete_not_missing_when_it_was_not_inspected() -> (
    None
):
    evidence = InstalledEvidence(
        (), BASIS_REFRESH, True, uninspected_roots=frozenset({"forge_data"})
    )
    report = report_for(evidence)
    assert report["identity-clip-vit-h-image-encoder"]["status"] == INCOMPLETE
    assert report["identity-insightface-antelopev2"]["files"][0]["reason_codes"] == [
        "root_not_inspected"
    ]
    assert (
        report["identity-ip-adapter-plus-face-sdxl"]["status"] == MISSING
    )  # the registry did look at the ControlNet folder


def test_a_changed_converted_file_is_a_mismatch_and_an_unpinned_name_is_not_ready() -> None:
    files = list(installed().files)
    index = next(
        i for i, f in enumerate(files) if f.relative == "ip-adapter-faceid-plusv2_sdxl.safetensors"
    )
    files[index] = InstalledFile(
        "controlnet", files[index].relative, files[index].size_bytes, "0" * 64
    )
    report = report_for(InstalledEvidence(tuple(files), BASIS_REFRESH, True))
    assert report["identity-ip-adapter-faceid-plusv2-sdxl"]["status"] == MISMATCH
    assert report["identity-ip-adapter-faceid-plusv2-sdxl"]["ready_for_use"] is False


def test_the_capability_is_rederived_from_product_pins_so_a_catalog_claim_alone_grants_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(ident, "IDENTITY_ADMITTED_SHA256", frozenset())
    report = report_for(installed())
    assert report["identity-ip-adapter-plus-face-sdxl"]["status"] == UNSUPPORTED
    assert report["identity-ip-adapter-plus-face-sdxl"]["reason_codes"] == [
        "digest_not_pinned_by_identity_policy"
    ]


# -- the schema --------------------------------------------------------------------------------------------------------


def _entry(**changes) -> dict:
    raw = {
        "id": "x",
        "title": "x",
        "category": "identity_weights",
        "capability": {
            "id": "identity_companion.x",
            "policy": "supported_now",
            "modality": None,
            "reason_codes": [],
            "basis": "b",
        },
        "source": {
            "publisher_repo": "o/r",
            "url": "https://huggingface.co/o/r",
            "revision": "r",
            "revision_status": "pinned",
            "license": {},
        },
        "placement": {
            "root": "forge_data",
            "directory": "insightface/models/buffalo_l",
            "instructions": "i",
        },
        "files": [
            {
                "role": "w",
                "required": True,
                "description": "d",
                "variants": [variant("a.onnx", "a" * 64)],
            }
        ],
    }
    raw.update(changes)
    return {
        "contract": "curated_asset_catalog/1",
        "catalog_version": "v",
        "description": "d",
        "hash_semantics": "h",
        "resources": [raw],
    }


def test_the_forge_data_root_needs_a_directory_and_a_known_extension_and_a_known_source() -> None:
    assert (
        parse_catalog(_entry()).resources[0].placement_directory == "insightface/models/buffalo_l"
    )
    for bad in (
        _entry(placement={"root": "forge_data", "directory": "", "instructions": "i"}),
        _entry(placement={"root": "forge_data", "directory": "../up", "instructions": "i"}),
        _entry(placement={"root": "controlnet", "directory": "x", "instructions": "i"}),
        _entry(
            source={
                "publisher_repo": "o/r",
                "url": "https://example.com/r",
                "revision": "r",
                "revision_status": "pinned",
                "license": {},
            }
        ),
    ):
        with pytest.raises(CatalogError):
            parse_catalog(bad)


def test_a_converted_variant_must_record_a_different_upstream_digest_and_its_own_status() -> None:
    good = variant("a.onnx", "b" * 64)
    good.update(
        hash_status="verified_conversion",
        converted_from={
            "upstream_path": "a.bin",
            "upstream_sha256": "c" * 64,
            "upstream_size": 5,
            "method": "m",
        },
    )
    raw = _entry(files=[{"role": "w", "required": True, "description": "d", "variants": [good]}])
    assert parse_catalog(raw).resources[0].files[0].variants[0].converted_from["upstream_size"] == 5
    for change in (
        {"hash_status": "verified_upstream"},
        {"converted_from": {**good["converted_from"], "upstream_sha256": "b" * 64}},
        {"converted_from": {k: v for k, v in good["converted_from"].items() if k != "method"}},
    ):
        broken = _entry(
            files=[
                {
                    "role": "w",
                    "required": True,
                    "description": "d",
                    "variants": [{**good, **change}],
                }
            ]
        )
        with pytest.raises(CatalogError):
            parse_catalog(broken)


# -- collecting the Forge data folder ---------------------------------------------------------------------------------


def _forge_catalog(data: bytes):
    return make_catalog(
        {
            **resource("enc", [], root="auxiliary"),
            "category": "identity_weights",
            "capability": {
                "id": "identity_companion.test",
                "policy": "supported_now",
                "modality": None,
                "reason_codes": [],
                "basis": "b",
            },
            "placement": {
                "root": "forge_data",
                "directory": "ControlNetPreprocessor",
                "instructions": "i",
            },
            "files": [
                {
                    "role": "w",
                    "required": True,
                    "description": "d",
                    "variants": [
                        {
                            **variant(
                                "CLIP-ViT-H-14.safetensors", hashlib.sha256(data).hexdigest()
                            ),
                            "upstream_path": "p",
                        }
                    ],
                }
            ],
            "source": {
                "publisher_repo": "o/r",
                "url": "https://huggingface.co/o/r",
                "revision": "r",
                "revision_status": "pinned",
                "license": {},
            },
        }
    )


def test_the_collector_hashes_only_the_pinned_names_in_a_given_forge_data_dir(
    tmp_path: Path,
) -> None:
    data = b"fake encoder"
    catalog = _forge_catalog(data)
    registry = make_registry(tmp_path)
    forge = tmp_path / "forge"
    target = forge / "models" / "ControlNetPreprocessor"
    target.mkdir(parents=True)
    (target / "CLIP-ViT-H-14.safetensors").write_bytes(data)
    (target / "something-else.safetensors").write_bytes(b"never opened")

    seen = collect_installed_evidence(registry, catalog, refresh=True, forge_data_dir=forge)
    assert seen.uninspected_roots == frozenset()
    assert [(f.root, f.relative, f.sha256) for f in seen.files if f.root == "forge_data"] == [
        (
            "forge_data",
            "ControlNetPreprocessor/CLIP-ViT-H-14.safetensors",
            hashlib.sha256(data).hexdigest(),
        )
    ]

    absent = collect_installed_evidence(
        registry, catalog, refresh=True, forge_data_dir=tmp_path / "nowhere"
    )
    assert absent.uninspected_roots == frozenset() and not [
        f for f in absent.files if f.root == "forge_data"
    ]
    blind = collect_installed_evidence(registry, catalog, refresh=True)
    assert blind.uninspected_roots == frozenset({"forge_data"})
    unrefreshed = collect_installed_evidence(registry, catalog, refresh=False, forge_data_dir=forge)
    assert unrefreshed.uninspected_roots == frozenset({"forge_data"})
