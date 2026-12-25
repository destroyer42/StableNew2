"""MFP-A: SDXL LoRAs through the shared fit rule, on the Forge/A1111 path and on ComfyUI (no network, no GPU)."""

from __future__ import annotations

import json
import logging
import struct
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.assets import AssetRegistry
from src.assets.compatibility import CompatibilityProfile, CompatibilityStatus, ModelFamily
from src.image_backends import ImageExecutionRequest
from src.image_backends.a1111_webui_backend import A1111WebUIImageBackend
from src.image_backends.comfy_sdxl_profile import (
    SdxlComfyError,
    resolve_sdxl_comfy_plan,
    unsupported_features,
)
from src.image_backends.forge_klein_lora import RegistryLoraResolver
from src.image_backends.sdxl_lora_fit import (
    SDXL_RULE,
    SdxlLoraError,
    check_sdxl_loras,
)

SDXL_LOOKUP = Mock(
    return_value=CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SDXL, ())
)


def _safetensors(path: Path, metadata: dict[str, str] | None = None) -> None:
    """A kohya sd-scripts style header: ``__metadata__`` strings, no tensors."""

    header = json.dumps({"__metadata__": metadata or {}}).encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"x")


@pytest.fixture
def resolver(tmp_path: Path) -> RegistryLoraResolver:
    lora = tmp_path / "webui" / "models" / "Lora"
    _safetensors(lora / "sdxl_ok.safetensors", {"ss_base_model_version": "sdxl_base_v1-0"})
    _safetensors(lora / "pony_one.safetensors", {"ss_base_model_version": "Pony"})
    _safetensors(lora / "sd15_old.safetensors", {"ss_base_model_version": "sd_v1"})
    _safetensors(lora / "silent.safetensors")
    for i in range(10):
        _safetensors(lora / f"l{i}.safetensors", {"ss_base_model_version": "sdxl_base_v1-0"})
    registry = AssetRegistry(tmp_path / "webui", cache_path=tmp_path / "state" / "assets.json")
    return RegistryLoraResolver(registry, rule=SDXL_RULE)


def _tags(*items: tuple[str, float]) -> str:
    return "a castle " + " ".join(f"<lora:{n}:{w:g}>" for n, w in items)


def test_sdxl_header_passes_with_no_warning(resolver) -> None:
    result = check_sdxl_loras(
        _tags(("sdxl_ok", 0.8)), resolver=resolver, model_name="x.safetensors"
    )
    assert result.problems == () and result.warnings == ()


def test_sd15_header_is_refused_with_the_rules_remedy(resolver) -> None:
    result = check_sdxl_loras(_tags(("sd15_old", 0.8)), resolver=resolver)
    assert len(result.problems) == 1
    assert "'sd15_old' is not made for SDXL" in result.problems[0]
    assert ".civitai.info" in result.problems[0]


def test_a_file_that_names_no_family_runs_as_today(resolver) -> None:
    result = check_sdxl_loras(_tags(("silent", 1.0), ("not_in_registry", 1.0)), resolver=resolver)
    assert result.problems == () and result.warnings == ()


def test_pony_lora_on_an_illustrious_checkpoint_only_warns(resolver) -> None:
    result = check_sdxl_loras(
        _tags(("pony_one", 0.8)), resolver=resolver, model_name="illustriousXL_v1.safetensors"
    )
    assert result.problems == ()
    assert len(result.warnings) == 1 and "Pony" in result.warnings[0]
    same = check_sdxl_loras(
        _tags(("pony_one", 0.8)), resolver=resolver, model_name="ponyDiffusionV6XL.safetensors"
    )
    assert same.warnings == ()


def test_the_lora_file_name_never_decides(resolver) -> None:
    # "pony_one" is a Pony LoRA by its header; a checkpoint-less job has nothing to compare it with
    assert check_sdxl_loras(_tags(("pony_one", 1.0)), resolver=resolver).warnings == ()


def test_count_and_weight_limits(resolver) -> None:
    four = _tags(*[(f"l{i}", 1.0) for i in range(4)])
    assert check_sdxl_loras(four, resolver=resolver) == check_sdxl_loras(four, resolver=None)
    assert check_sdxl_loras(four, resolver=resolver).warnings == ()
    five = _tags(*[(f"l{i}", 1.0) for i in range(5)])
    assert len(check_sdxl_loras(five, resolver=resolver).warnings) == 1
    eight = _tags(*[(f"l{i}", 1.0) for i in range(8)])
    assert check_sdxl_loras(eight, resolver=resolver).problems == ()
    nine = _tags(*[(f"l{i}", 1.0) for i in range(9)])
    assert "at most 8" in check_sdxl_loras(nine, resolver=resolver).problems[0]
    edges = _tags(("l0", -2.0), ("l1", 2.0), ("l2", 0.0))
    assert check_sdxl_loras(edges, resolver=resolver).problems == ()
    too_high = check_sdxl_loras(_tags(("l0", 2.5)), resolver=resolver).problems
    assert "outside the SDXL range" in too_high[0]
    assert "outside" in check_sdxl_loras(_tags(("l0", -2.5)), resolver=resolver).problems[0]


def _backend(resolver) -> A1111WebUIImageBackend:
    backend = A1111WebUIImageBackend(transition=Mock(), identity_attestor=Mock())
    backend.sdxl_lora_resolver = resolver
    backend.sdxl_family_lookup = SDXL_LOOKUP
    return backend


def _request(prompt: str, model: str = "juggernaut.safetensors") -> ImageExecutionRequest:
    return ImageExecutionRequest(
        backend_id="a1111_webui",
        stage_name="txt2img",
        stage_config={},
        output_dir=Path("out"),
        prompt=prompt,
        selected_model=model,
    )


def test_forge_path_refuses_and_warns_with_the_same_words(resolver, caplog) -> None:
    backend = _backend(resolver)
    pipeline = Mock()
    with pytest.raises(SdxlLoraError) as refused:
        backend.execute(pipeline, _request(_tags(("sd15_old", 0.8))))
    with pytest.raises(SdxlLoraError, match="at most 8"):
        backend.execute(pipeline, _request(_tags(*[(f"l{i}", 1.0) for i in range(9)])))
    with caplog.at_level(logging.WARNING):
        backend._enforce_sdxl_loras(
            _tags(*[(f"l{i}", 1.0) for i in range(5)]), "juggernaut.safetensors"
        )
    assert "5 LoRAs are used" in caplog.text
    backend._transition.prepare_for.assert_not_called()  # refused before any runtime work
    # the queue-time check (what a phone-originated job meets too) says the same, also through a subclass override
    njr = SimpleNamespace(
        positive_prompt=_tags(("sd15_old", 0.8)),
        base_model="juggernaut.safetensors",
        backend_options={},
    )

    class Overriding(A1111WebUIImageBackend):
        def validate_njr_intent(self, njr, stage_names):
            raise AssertionError("the SDXL check must run first")

    override = Overriding(transition=Mock(), identity_attestor=Mock())
    override.sdxl_lora_resolver, override.sdxl_family_lookup = resolver, SDXL_LOOKUP
    for target in (backend, override):
        with pytest.raises(SdxlLoraError) as at_queue:
            target.validate_njr_intent(njr, ["txt2img"])
        assert str(at_queue.value) == str(refused.value)


def test_forge_path_leaves_other_checkpoints_and_unregistered_ones_alone(resolver) -> None:
    backend = _backend(resolver)
    backend.sdxl_family_lookup = Mock(
        return_value=CompatibilityProfile(CompatibilityStatus.RESOLVED, ModelFamily.SD1, ())
    )
    # A weight and a LoRA the SDXL rule refuses: a refusal raises.
    prompt = _tags(("sd15_old", 5.0))
    assert backend._validate_request(_request(prompt)) is None  # an SD1.5 checkpoint: not this rule
    backend.sdxl_family_lookup.assert_called()
    backend.sdxl_family_lookup = Mock(return_value=None)
    assert backend._enforce_sdxl_loras(prompt, "a.safetensors") is None  # unknown: runs as today
    backend.sdxl_family_lookup.assert_called()
    backend.sdxl_family_lookup = SDXL_LOOKUP
    with pytest.raises(SdxlLoraError):  # the same prompt on an SDXL checkpoint
        backend._enforce_sdxl_loras(prompt, "juggernaut.safetensors")


def _plan(prompt: str, resolver, model: str = "juggernaut.safetensors"):
    return resolve_sdxl_comfy_plan(
        model_name=model,
        stage_config={},
        execution_config={},
        prompt=prompt,
        negative_prompt="",
        sampler="Euler a",
        scheduler="Karras",
        steps=20,
        cfg_scale=6.0,
        width=1024,
        height=1024,
        seed=1,
        family_lookup=SDXL_LOOKUP,
        lora_resolver=resolver,
    )


def test_comfy_path_has_the_same_refusals_and_passes_in_limit_jobs(resolver) -> None:
    assert [i.weight for i in _plan(_tags(("sdxl_ok", -2.0), ("l1", 2.0)), resolver).loras] == [
        -2.0,
        2.0,
    ]
    with pytest.raises(SdxlComfyError) as refused:
        _plan(_tags(("sd15_old", 0.8)), resolver)
    forge_words = pytest.raises(SdxlLoraError)
    with forge_words as forge:
        _backend(resolver)._enforce_sdxl_loras(_tags(("sd15_old", 0.8)), "juggernaut.safetensors")
    assert str(refused.value) == str(forge.value)
    with pytest.raises(SdxlComfyError, match="outside the SDXL range"):
        _plan(_tags(("l0", 3.0)), resolver)
    assert len(_plan(_tags(("silent", 1.0)), resolver).loras) == 1


def test_comfy_sdxl_takes_the_style_lora() -> None:
    assert unsupported_features({"txt2img": {"style_lora": {"enabled": True}}}) == []
