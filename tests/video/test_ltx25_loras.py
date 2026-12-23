"""VIDEO-LORA-LTX25: the LoRA slot of the LTX-2.5 versions, with fakes only (no model, no ComfyUI)."""

from __future__ import annotations

import json
import struct
from types import SimpleNamespace

import pytest

from src.assets import AssetRegistry
from src.image_backends.forge_klein_lora import (
    KleinLoraDecision,
    KleinLoraStatus,
    RegistryLoraResolver,
    classify_lora_fit,
)
from src.video.comfy_workflow_backend import ComfyWorkflowVideoBackend
from src.video.ltx25_loras import (
    LTX2_RULE,
    LTX25_LORA_VERSIONS,
    accepts_ltx_loras,
    apply_ltx_loras,
    available_ltx_loras,
    ltx_lora_file_issues,
    resolve_ltx_loras,
    unlisted_ltx_lora_files,
)
from src.video.wan_helper_loras import unlisted_helper_files
from src.video.workflow_catalog import build_builtin_workflow_specs
from src.video.workflow_catalog_ltx25 import LTX25_ID, LTX25_VERSION, build_ltx25_spec

SPECS = {(s.workflow_id, s.workflow_version): s for s in build_builtin_workflow_specs()}


def _fits(name: str) -> KleinLoraDecision:
    return KleinLoraDecision(
        name, KleinLoraStatus.COMPATIBLE, "ok", "embedded_metadata:x", "LTX-2", "a" * 64
    )


def _refuses(name: str) -> KleinLoraDecision:
    return KleinLoraDecision(
        name, KleinLoraStatus.INCOMPATIBLE, "its metadata names a different model ('Wan')"
    )


def _record(base: str) -> SimpleNamespace:
    return SimpleNamespace(
        sha256="b" * 64,
        embedded_metadata={"ss_base_model_version": base},
        locations=(),
        compatibility=None,
    )


@pytest.mark.parametrize("base", ["LTX-2", "LTXV 2.5", "ltx2_distilled", "Lightricks/LTX-2.5"])
def test_ltx2_metadata_is_admitted(base: str) -> None:
    assert classify_lora_fit(LTX2_RULE, "x.safetensors", _record(base)).runnable


@pytest.mark.parametrize(
    "base", ["Wan 2.2", "Flux.1 D", "LTXV 0.9.7", "Z-Image Turbo", "Qwen-Image"]
)
def test_other_families_are_refused_with_a_reason(base: str) -> None:
    decision = classify_lora_fit(LTX2_RULE, "x.safetensors", _record(base))
    assert not decision.runnable and decision.reason


def test_file_without_metadata_is_unverified() -> None:
    record = SimpleNamespace(
        sha256="c" * 64, embedded_metadata={}, locations=(), compatibility=None
    )
    assert (
        classify_lora_fit(LTX2_RULE, "x.safetensors", record).status is KleinLoraStatus.UNVERIFIED
    )


def test_only_the_new_versions_take_a_lora_and_old_ones_are_unchanged() -> None:
    for workflow_id, base, new in LTX25_LORA_VERSIONS:
        assert accepts_ltx_loras(SPECS[(workflow_id, new)])
        assert not accepts_ltx_loras(SPECS[(workflow_id, base)])
        old, fresh = SPECS[(workflow_id, base)], SPECS[(workflow_id, new)]
        assert fresh.backend_defaults["prompt_template"] == old.backend_defaults["prompt_template"]
        assert "LoRA" in fresh.backend_defaults["licence_warning"]["why"]
    assert (
        build_ltx25_spec(LTX25_ID, LTX25_VERSION).backend_defaults
        == SPECS[(LTX25_ID, LTX25_VERSION)].backend_defaults
    )


def test_resolve_freezes_the_choice_and_refuses_a_wrong_family() -> None:
    spec = SPECS[("ltx25_distilled_i2v_v1", "1.3.0")]
    frozen = resolve_ltx_loras(spec, [{"name": "style.safetensors", "strength": "0.8"}], _fits)
    assert frozen and frozen[0]["strength"] == 0.8 and frozen[0]["sha256"] == "a" * 64
    assert resolve_ltx_loras(spec, None, _fits) is None
    with pytest.raises(ValueError, match="different model"):
        resolve_ltx_loras(spec, [{"name": "wan.safetensors"}], _refuses)
    with pytest.raises(ValueError, match="strength"):
        resolve_ltx_loras(spec, [{"name": "a.safetensors", "strength": 9}], _fits)
    with pytest.raises(ValueError, match="At most"):
        resolve_ltx_loras(spec, [{"name": "a"}, {"name": "b"}], _fits)
    old = SPECS[("ltx25_distilled_i2v_v1", "1.2.0")]
    with pytest.raises(ValueError, match="does not take a LoRA"):
        resolve_ltx_loras(old, [{"name": "a"}], _fits)


@pytest.mark.parametrize("workflow_id,new", [(w, n) for w, _b, n in LTX25_LORA_VERSIONS])
def test_graph_gets_one_loader_after_the_transformer(workflow_id: str, new: str) -> None:
    spec = SPECS[(workflow_id, new)]
    graph = spec.backend_defaults["prompt_template"]
    frozen = resolve_ltx_loras(spec, [{"name": "sub/style.safetensors", "strength": 0.7}], _fits)
    out = apply_ltx_loras(spec, graph, frozen)
    loaders = [n for n in out.values() if n["class_type"] == "LoraLoaderModelOnly"]
    assert len(loaders) == 1 and loaders[0]["inputs"]["lora_name"] == "sub/style.safetensors"
    assert loaders[0]["inputs"]["model"] == ["1", 0]
    users = [(i, k) for i, n in out.items() for k, v in n["inputs"].items() if v == ["1", 0]]
    assert users == [
        ("101", "model")
    ]  # every other user of the transformer now takes the LoRA's output
    assert apply_ltx_loras(spec, graph, []) == graph
    assert "101" not in graph


def test_file_checks(tmp_path) -> None:
    import hashlib

    path = tmp_path / "a.safetensors"
    path.write_bytes(b"lora")
    good = [{"name": "a.safetensors", "sha256": hashlib.sha256(b"lora").hexdigest()}]
    assert ltx_lora_file_issues(good, [tmp_path]) == ()
    assert ltx_lora_file_issues([{**good[0], "sha256": "0" * 64}], [tmp_path])
    assert ltx_lora_file_issues([{"name": "gone.safetensors", "sha256": "0"}], [tmp_path])
    info = {"LoraLoaderModelOnly": {"input": {"required": {"lora_name": [["a.safetensors"]]}}}}
    assert unlisted_ltx_lora_files(good, info) == ()
    assert unlisted_ltx_lora_files([{"name": "b.safetensors"}], info) == ("b.safetensors",)


@pytest.mark.parametrize("listed", ["sub/style.safetensors", "sub\\style.safetensors"])
@pytest.mark.parametrize("combo", [False, True])
def test_a_lora_in_a_subfolder_is_found_and_sent_as_comfyui_lists_it(
    listed: str, combo: bool
) -> None:
    entry = ["COMBO", {"options": [listed]}] if combo else [[listed]]
    info = {"LoraLoaderModelOnly": {"input": {"required": {"lora_name": entry}}}}
    assert unlisted_ltx_lora_files([{"name": "sub/style.safetensors"}], info) == ()
    assert unlisted_ltx_lora_files([{"name": "style.safetensors"}], info) == ("style.safetensors",)
    helper = [
        {
            "files": {
                "high": {"name": "sub/style.safetensors"},
                "low": {"name": "sub/gone.safetensors"},
            }
        }
    ]
    assert unlisted_helper_files(helper, info) == ("sub/gone.safetensors",)

    workflow_id, _base, version = LTX25_LORA_VERSIONS[0]
    spec = SPECS[(workflow_id, version)]
    frozen = resolve_ltx_loras(spec, [{"name": "sub/style.safetensors", "strength": 0.7}], _fits)
    graph = apply_ltx_loras(spec, spec.backend_defaults["prompt_template"], frozen)
    sent = ComfyWorkflowVideoBackend._normalize_prompt_payload_for_comfy(
        _NoUploads(), graph, client=None, object_info=info
    )
    names = [
        n["inputs"]["lora_name"] for n in sent.values() if n["class_type"] == "LoraLoaderModelOnly"
    ]
    assert names == [listed]
    assert frozen[0]["name"] == "sub/style.safetensors"  # the frozen job keeps its own spelling


class _NoUploads(ComfyWorkflowVideoBackend):
    def __init__(self) -> None:
        pass

    def _upload_image_for_load_image(self, _client, raw_value, _cache, **_kwargs):  # type: ignore[override]
        return str(raw_value)


# --- the real registry, a synthetic LoRA folder (no fakes on the lookup path) ----------------------


def _write_lora(root, relative: str, base: str) -> None:
    path = root / "models" / "Lora" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    header = {
        "w": {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]},
        "__metadata__": {"ss_base_model_version": base},
    }
    blob = json.dumps(header).encode()
    path.write_bytes(struct.pack("<Q", len(blob)) + blob + relative.encode()[:4].ljust(4, b"\0"))


def _real_resolver(tmp_path) -> RegistryLoraResolver:
    _write_lora(tmp_path, "sub/style.safetensors", "LTX-2")
    _write_lora(tmp_path, "flat.safetensors", "ltx2_distilled")
    _write_lora(tmp_path, "wan.safetensors", "Wan 2.2")
    registry = AssetRegistry(tmp_path, cache_path=tmp_path / "cache.json")
    return RegistryLoraResolver(registry, rule=LTX2_RULE)


@pytest.mark.parametrize(
    "typed", ["sub/style.safetensors", "sub\\style.safetensors", "sub/style", "SUB/Style"]
)
def test_a_picked_or_typed_name_resolves_through_the_real_registry(tmp_path, typed: str) -> None:
    spec = SPECS[("ltx25_distilled_i2v_v1", "1.3.0")]
    frozen = resolve_ltx_loras(spec, [{"name": typed, "strength": 0.6}], _real_resolver(tmp_path))
    assert frozen
    assert frozen[0]["name"] == "sub/style.safetensors"  # the file ComfyUI lists, extension kept
    assert len(frozen[0]["sha256"]) == 64 and frozen[0]["evidence_source"]


def test_a_typed_bare_name_resolves_to_its_comfy_file(tmp_path) -> None:
    spec = SPECS[("ltx25_distilled_i2v_v1", "1.3.0")]
    frozen = resolve_ltx_loras(spec, [{"name": "flat"}], _real_resolver(tmp_path))
    assert frozen and frozen[0]["name"] == "flat.safetensors"


def test_real_registry_still_refuses_other_families_and_unknown_files(tmp_path) -> None:
    spec = SPECS[("ltx25_distilled_i2v_v1", "1.3.0")]
    resolver = _real_resolver(tmp_path)
    with pytest.raises(ValueError, match="is not used"):
        resolve_ltx_loras(spec, [{"name": "wan.safetensors"}], resolver)
    with pytest.raises(ValueError, match="is not used"):
        resolve_ltx_loras(spec, [{"name": "missing.safetensors"}], resolver)


def test_every_listed_picker_name_is_accepted_when_it_fits(tmp_path) -> None:
    spec = SPECS[("ltx25_distilled_i2v_v1", "1.3.0")]
    resolver = _real_resolver(tmp_path)
    rows = available_ltx_loras(resolver)
    assert {row["name"] for row in rows} == {
        "sub/style.safetensors",
        "flat.safetensors",
        "wan.safetensors",
    }
    for row in rows:
        if row["fits"]:
            frozen = resolve_ltx_loras(spec, [{"name": row["name"]}], resolver)
            assert frozen and frozen[0]["name"] == row["name"]
