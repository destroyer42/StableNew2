"""LORA-EMBEDDED-BASE-MODEL: a LoRA's own ``base_model`` header key counts as evidence of its model.

Tiny synthetic safetensors headers in tmp_path; no real model, no network.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from src.assets import AssetKind, AssetRegistry
from src.image_backends.comfy_qwen_image_lora import QWEN_IMAGE_20B_RULE, QWEN_IMAGE_21_RULE
from src.image_backends.forge_klein_lora import classify_lora_fit


def _lora(webui: Path, metadata: dict[str, str] | None, sidecar: dict | None = None):
    path = webui / "models" / "Lora" / "anime.safetensors"
    path.parent.mkdir(parents=True, exist_ok=True)
    header = json.dumps({"__metadata__": metadata or {}}).encode()
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"x")
    if sidecar is not None:
        path.with_suffix(path.suffix + ".civitai.info").write_text(
            json.dumps(sidecar), encoding="utf-8"
        )
    registry = AssetRegistry(webui, cache_path=webui.parent / "state" / "assets.json")
    return registry.refresh().snapshot.records_for(AssetKind.LORA)[0]


def _status(rule, record) -> str:
    return classify_lora_fit(rule, "anime", record).status.value


def test_own_base_model_key_names_the_qwen_21_model(tmp_path: Path) -> None:
    record = _lora(tmp_path / "w", {"base_model": "Qwen/Qwen-Image-2.1"})
    decision = classify_lora_fit(QWEN_IMAGE_21_RULE, "anime", record)
    assert decision.status.value == "compatible"
    assert decision.evidence_source == "embedded_metadata:base_model"
    assert _status(QWEN_IMAGE_20B_RULE, record) == "incompatible"


def test_unknown_value_stays_unverified(tmp_path: Path) -> None:
    record = _lora(tmp_path / "w", {"base_model": "my-custom-thing"})
    assert _status(QWEN_IMAGE_21_RULE, record) == "unverified"


@pytest.mark.parametrize("metadata", [{}, {"other": "x"}])
def test_no_base_model_key_is_unchanged(tmp_path: Path, metadata) -> None:
    assert _status(QWEN_IMAGE_21_RULE, _lora(tmp_path / "w", metadata)) == "unverified"


def test_matching_sidecar_still_compatible(tmp_path: Path) -> None:
    record = _lora(
        tmp_path / "w", {"base_model": "Qwen/Qwen-Image-2.1"}, {"baseModel": "Qwen-Image-2.1"}
    )
    assert _status(QWEN_IMAGE_21_RULE, record) == "compatible"


def test_conflict_between_header_and_sidecar_is_not_runnable(tmp_path: Path) -> None:
    record = _lora(
        tmp_path / "w", {"base_model": "Qwen/Qwen-Image-2.1"}, {"baseModel": "Qwen/Qwen-Image"}
    )
    assert _status(QWEN_IMAGE_21_RULE, record) in {"conflicting", "unverified"}
    assert _status(QWEN_IMAGE_21_RULE, record) != "compatible"


def test_unreadable_header_is_unchanged(tmp_path: Path) -> None:
    webui = tmp_path / "w"
    path = webui / "models" / "Lora" / "anime.safetensors"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"not a model")
    record = (
        AssetRegistry(webui, cache_path=tmp_path / "s" / "a.json")
        .refresh()
        .snapshot.records_for(AssetKind.LORA)[0]
    )
    assert _status(QWEN_IMAGE_21_RULE, record) == "unverified"
