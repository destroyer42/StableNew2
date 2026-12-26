"""KLEIN-COMFY-NEG-LORA: one Klein (ComfyUI) version for negative words and a LoRA together (CPU only: no ComfyUI, no GPU)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from src.image_backends.comfy_klein_graphs import (
    KLEIN_COMFY_T2I,
    KLEIN_COMFY_T2I_LORA,
    KLEIN_COMFY_T2I_NAG,
    KLEIN_COMFY_T2I_NAG_LORA,
    template_sha256,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_LORA_NEGATIVE_PROFILE as V8,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_MODEL_NAME,
    KLEIN_COMFY_PROFILE_V3,
    KLEIN_COMFY_PROFILE_V5,
    KLEIN_COMFY_PROFILE_V7,
    KLEIN_COMFY_PROFILES,
    LATEST_KLEIN_COMFY_PROFILE,
    KleinComfyProfileError,
    klein_comfy_profile_for_reference,
    validate_klein_comfy_njr,
)
from src.image_backends.forge_klein_lora import KleinLoraStatus
from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V1, latest_klein_profile
from src.image_backends.model_policy import policy_for_profile
from src.pipeline.comfy_lora_negative import lora_and_negative_parts, version_for_lora_and_negative
from src.pipeline.image_engine_choice import (
    ENGINE_CHOICE_KEY,
    OperationNotSupportedError,
    on_fixed_engine,
)
from src.pipeline.job_builder_v2 import JobBuilderV2
from src.pipeline.job_models_v2 import NormalizedJobRecord
from src.pipeline.njr_compiler import _with_model
from src.pipeline.njr_core_v26 import thaw_json
from tests.image_backends.test_comfy_klein_profile import (
    LORA,
    TAGGED,
    Pipeline,
    build,
    decide,
    lora_backend,
    nag_info,
    request,
)
from tests.pipeline.test_prompt_pack_job_builder import SequentialIdGenerator

NEGATIVE = "crowds of people"
#: What each case sent before version 8, and the graph its record names.
CASES = {
    "none": ({}, KLEIN_COMFY_PROFILE_V5, KLEIN_COMFY_T2I),
    "negative": ({"negative": NEGATIVE}, KLEIN_COMFY_PROFILE_V5, KLEIN_COMFY_T2I_NAG),
    "lora": ({"loras": (("ink.safetensors", 0.8),)}, KLEIN_COMFY_PROFILE_V3, KLEIN_COMFY_T2I_LORA),
    "both": (
        {"negative": NEGATIVE, "loras": (("ink.safetensors", 0.8),)},
        KLEIN_COMFY_PROFILE_V7,
        KLEIN_COMFY_T2I_NAG_LORA,
    ),
}


def options(profile: Any = V8) -> dict[str, Any]:
    return {"image": {"backend_id": "comfyui", "model_profile": profile.reference()}}


def compiled(prompt: str = TAGGED, negative: str = NEGATIVE, **config: Any) -> NormalizedJobRecord:
    base = {
        "model": KLEIN_COMFY_MODEL_NAME,
        "txt2img": {"model": KLEIN_COMFY_MODEL_NAME},
        "prompt": prompt,
        "negative_prompt": negative,
        "width": 1024,
        "height": 1024,
        **config,
    }
    builder = JobBuilderV2(time_fn=lambda: 1.0, id_fn=SequentialIdGenerator())
    (record,) = builder.build_jobs(base_config=base)
    return record


def frozen(record: NormalizedJobRecord) -> dict[str, Any]:
    return dict(record.backend_options["image"]["model_profile"])


def with_reference(record: NormalizedJobRecord, profile: Any) -> NormalizedJobRecord:
    backend_options = thaw_json(record.workload.backend_options)
    backend_options["image"]["model_profile"] = profile.reference()
    return replace(record, workload=replace(record.workload, backend_options=backend_options))


@pytest.fixture(autouse=True)
def known_lora(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.image_backends.exact_model_profile.RegistryLoraResolver", lambda **_options: decide()
    )


@pytest.fixture(params=["comfyui", "automatic"])
def engine_setting(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(
        "src.api.webui_runtime_identity.load_backend_settings",
        lambda *_args, **_kwargs: {"image_backend_default": request.param},
    )
    return str(request.param)


def test_version_8_takes_both_and_selecting_the_model_still_freezes_version_5() -> None:
    assert V8.supports_negative_prompt and V8.max_loras == 1 and not V8.supports_face_pass
    assert replace(
        V8,
        version=5,
        graph_version=KLEIN_COMFY_PROFILE_V5.graph_version,
        qualification_status=KLEIN_COMFY_PROFILE_V5.qualification_status,
        max_loras=0,
    ) == (KLEIN_COMFY_PROFILE_V5)
    assert LATEST_KLEIN_COMFY_PROFILE is KLEIN_COMFY_PROFILE_V5
    assert policy_for_profile(V8).feature("lora").supported
    assert [profile.version for profile in KLEIN_COMFY_PROFILES] == list(range(1, 9))
    for profile in KLEIN_COMFY_PROFILES:
        assert klein_comfy_profile_for_reference(profile.reference()) is profile


@pytest.mark.parametrize("case", CASES)
def test_each_case_builds_the_graph_of_the_version_that_had_it(case: str) -> None:
    words, before, _graph = CASES[case]
    assert build(V8, **words) == build(before, **words)
    assert template_sha256(V8, **words) == template_sha256(before, **words)


@pytest.mark.parametrize("case", ["none", "negative", "lora"])
def test_a_job_with_one_or_neither_sends_the_same_request_as_before(
    tmp_path: Path, case: str
) -> None:
    _words, before, graph = CASES[case]
    sent = []
    for profile in (before, V8):
        folder = tmp_path / f"v{profile.version}"
        folder.mkdir()
        result, payload = run(folder, profile, lora=case == "lora", negative=case == "negative")
        assert result.backend_metadata["graph"] == graph.reference()
        sent.append(payload["prompt"])
    assert sent[0] == sent[1]


def run(folder: Path, profile: Any, *, lora: bool, negative: bool) -> tuple[Any, dict[str, Any]]:
    backend, client = lora_backend(folder)
    client.info.update({k: v for k, v in nag_info().items() if k not in client.info})
    result = backend.execute(
        Pipeline(),
        request(
            folder,
            backend_options=options(profile),
            prompt=TAGGED if lora else "A lantern",
            negative_prompt=NEGATIVE if negative else "",
        ),
    )
    assert result is not None
    return result, client.payloads[0]


def test_a_job_with_both_sends_the_lora_into_the_model_the_negative_words_steer(
    tmp_path: Path,
) -> None:
    result, payload = run(tmp_path, V8, lora=True, negative=True)
    graph = payload["prompt"]
    assert graph["16"]["inputs"]["lora_name"] == f"{LORA}.safetensors"
    assert graph["15"]["inputs"]["model"] == ["16", 0] == graph["10"]["inputs"]["model"]
    assert graph["6"]["inputs"]["model"] == ["15", 0]
    assert graph["5"]["inputs"]["text"] == "A lantern"
    assert graph["14"]["inputs"]["text"] == NEGATIVE
    assert result.backend_metadata["graph"] == KLEIN_COMFY_T2I_NAG_LORA.reference()
    assert result.backend_metadata["model_profile"] == V8.reference()


# -- which new job gets it -------------------------------------------------------------------------------------------


def test_a_new_job_with_both_freezes_version_8(engine_setting: str) -> None:
    record = compiled()
    assert frozen(record) == V8.reference()
    assert record.backend_options["image"]["backend_id"] == "comfyui"
    validate_klein_comfy_njr(record, ["txt2img"])


@pytest.mark.parametrize(
    ("prompt", "negative"), [(TAGGED, ""), ("A lantern", NEGATIVE), ("A lantern", "")]
)
def test_a_job_without_both_keeps_version_5(
    engine_setting: str, prompt: str, negative: str
) -> None:
    assert frozen(compiled(prompt, negative)) == KLEIN_COMFY_PROFILE_V5.reference()


def test_a_lora_that_does_not_fit_is_refused_before_the_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    unfit = decide(KleinLoraStatus.INCOMPATIBLE, "SDXL")
    monkeypatch.setattr(
        "src.image_backends.exact_model_profile.RegistryLoraResolver", lambda **_options: unfit
    )
    with pytest.raises(KleinComfyProfileError, match=LORA):
        compiled()


def test_forges_name_with_comfyui_fixed_gets_version_8_only_for_both(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    admitted = []
    monkeypatch.setattr("src.pipeline.image_admission.require_image_admission", admitted.append)
    record = compiled()
    forge = _with_model(
        record, KLEIN_PROFILE_V1.transformer.filename, latest_klein_profile().reference()
    )
    moved = on_fixed_engine(forge, rename=_with_model, stamp=lambda item: item)
    assert frozen(moved) == V8.reference() and moved.base_model == KLEIN_COMFY_MODEL_NAME
    assert len(admitted) == 1
    lora_only = replace(forge, workload=replace(forge.workload, negative_prompt=""))
    with pytest.raises(OperationNotSupportedError, match="takes no LoRA"):
        on_fixed_engine(lora_only, rename=_with_model, stamp=lambda item: item)


def test_a_stored_job_and_another_frozen_version_stay_as_they_are() -> None:
    record = compiled()
    for profile in KLEIN_COMFY_PROFILES:
        stored = with_reference(record, profile)
        replayed = NormalizedJobRecord.from_dict(json.loads(json.dumps(stored.to_dict())))
        assert frozen(replayed) == profile.reference()
        if profile is not KLEIN_COMFY_PROFILE_V5:
            assert lora_and_negative_parts(stored) == {}
    with pytest.raises(KleinComfyProfileError, match="no negative prompt"):
        validate_klein_comfy_njr(with_reference(record, KLEIN_COMFY_PROFILE_V3), ["txt2img"])


def test_a_job_automatic_placed_and_a_pack_with_its_own_lora_choice_are_left_alone() -> None:
    old = with_reference(compiled(), KLEIN_COMFY_PROFILE_V5)
    parts = lora_and_negative_parts(old)
    assert list(parts) == ["workload"]
    assert frozen(replace(old, **parts)) == V8.reference()
    for extra in (
        {ENGINE_CHOICE_KEY: {"mode": "automatic", "engine": "comfyui"}},
        {"klein_lora_selection": {"contract": "klein_lora_selection/1"}},
    ):
        metadata = {**thaw_json(old.provenance.metadata), **extra}
        noted = replace(old, provenance=replace(old.provenance, metadata=metadata))
        assert lora_and_negative_parts(noted) == {}


def test_only_the_version_a_selection_freezes_is_replaced() -> None:
    record = compiled()
    assert version_for_lora_and_negative(KLEIN_COMFY_PROFILE_V5, record) is V8
    assert version_for_lora_and_negative(KLEIN_COMFY_PROFILE_V7, record) is KLEIN_COMFY_PROFILE_V7
    assert version_for_lora_and_negative(KLEIN_PROFILE_V1, record) is KLEIN_PROFILE_V1
    plain = compiled("A lantern")
    assert version_for_lora_and_negative(KLEIN_COMFY_PROFILE_V5, plain) is KLEIN_COMFY_PROFILE_V5
