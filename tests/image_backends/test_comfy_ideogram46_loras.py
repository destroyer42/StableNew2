"""IDEOGRAM46-LORA-SLOT: which LoRAs Ideogram 4.6 takes, the header check, the graph with the slot and the job record."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.gui_v2.lora_browser import menu_loras
from src.image_backends.comfy_ideogram46_graphs import (
    IDEOGRAM46_T2I,
    IDEOGRAM46_T2I_LORA,
    _template,
    build_t2i_graph,
    canonical_sha256,
    graph_for_ideogram46_profile,
)
from src.image_backends.comfy_ideogram46_lora import (
    IDEOGRAM46_RULE,
    ideogram46_lora_selection,
    ideogram46_shape_problem,
)
from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_PROFILE_V1 as V1,
)
from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_PROFILE_V2 as V2,
)
from src.image_backends.comfy_ideogram46_profile import (
    Ideogram46ProfileError,
    validate_ideogram46_njr,
)
from src.image_backends.comfy_image_backend import ComfyImageUnavailable
from src.image_backends.comfy_sdxl_assets import ResolvedModelFile
from src.image_backends.exact_model_profile import profile_prompt_refusal, refuse_unproven_loras
from src.image_backends.forge_klein_lora import classify_lora_fit, unavailable_decision
from src.image_backends.ideogram4_lora import IDEOGRAM4_RULE
from src.image_backends.model_policy import policy_for_profile
from tests.gui_v2.test_lora_browser_240 import resource
from tests.helpers.comfy_image_fakes import Pipeline
from tests.image_backends.test_comfy_ideogram46_profile import (
    TwoStepClient,
    make_backend,
    object_info,
    request,
)
from tests.image_backends.test_comfy_qwen_image_loras import _record, write_lora

pytestmark = pytest.mark.usefixtures("isolated_cwd")

KEY = "diffusion_model.layers.0.attention.qkv.lora_A.weight"
SIZE = {"width": 1024, "height": 1024, "seed": 3, "filename_prefix": "x"}
OPTIONS = {"image": {"backend_id": "comfyui", "model_profile": V2.reference()}}


class Resolver:
    """Every LoRA names ``base_model``."""

    def __init__(self, base_model: str) -> None:
        self.base_model = base_model

    def for_rule(self, rule):
        return lambda name: classify_lora_fit(rule, name, _record(self.base_model))

    def __call__(self, name: str):
        return self.for_rule(IDEOGRAM46_RULE)(name)


fits, flux = Resolver("Ideogram 4.6"), Resolver("Flux.1 D")


def lora_backend(tmp_path, client, path):
    backend, manager = make_backend(tmp_path, client)
    backend._lora_resolver = fits
    backend._sdxl_assets = SimpleNamespace(
        resolve=lambda kind, name: ResolvedModelFile(
            kind, name, f"sub/{name}.safetensors", str(path), "a" * 64
        )
    )
    return backend, manager


def lora_info(*names: str):
    info = object_info()
    info["LoraLoaderModelOnly"] = {"input": {"required": {"lora_name": [list(names)]}}}
    return info


@pytest.mark.parametrize(
    ("base_model", "on_46", "on_4"),
    [
        ("Ideogram 4", "compatible", "compatible"),
        ("ideogram-ai/ideogram-4-fp8", "compatible", "compatible"),
        ("Ideogram 4.6", "compatible", "incompatible"),
        ("ideogram-ai/Ideogram-4.6-dev-Comfy", "compatible", "incompatible"),
        ("ideogram3", "incompatible", "incompatible"),
        ("Flux.1 D", "incompatible", "incompatible"),
        ("ideogram", "unverified", "unverified"),
        ("", "unverified", "unverified"),
    ],
)
def test_both_ideogram_4_and_46_loras_fit_46_only(base_model, on_46, on_4) -> None:
    record = _record(base_model)
    assert classify_lora_fit(IDEOGRAM46_RULE, "x", record).status.value == on_46
    assert classify_lora_fit(IDEOGRAM4_RULE, "x", record).status.value == on_4


@pytest.mark.parametrize(
    ("key", "width", "problem"),
    [
        (KEY, 4608, ""),
        ("lora_unet_layers_0_attention_qkv.lora_down.weight", 4608, ""),
        (KEY, 3072, "3072 wide"),
        # ComfyUI has no key map for these two: it would log them and make the picture without the LoRA.
        ("transformer.layers.0.attention.to_q.lora_A.weight", 4608, "no layers"),
        ("text_encoders.transformer.model.layers.0.self_attn.q_proj.alpha", 4096, "no layers"),
    ],
)
def test_the_header_check_refuses_what_comfyui_would_skip(tmp_path, key, width, problem) -> None:
    found = ideogram46_shape_problem(write_lora(tmp_path / "l", width, key))
    assert problem in found and bool(found) == bool(problem)
    (tmp_path / "bad").write_bytes(b"no")
    assert "cannot be read" in ideogram46_shape_problem(tmp_path / "bad")


def test_without_a_lora_the_new_version_builds_the_same_graph() -> None:
    assert replace(V2, version=1, graph_version="1.0.0", max_loras=0) == V1
    old = build_t2i_graph(V1, caption="a", **SIZE)
    assert canonical_sha256(build_t2i_graph(V2, caption="a", **SIZE)) == canonical_sha256(old)
    assert graph_for_ideogram46_profile(V1) is IDEOGRAM46_T2I
    assert graph_for_ideogram46_profile(V2) is IDEOGRAM46_T2I_LORA
    assert IDEOGRAM46_T2I_LORA.template_sha256 == _template(V2)["t2i"]


def test_loras_are_chained_between_the_model_and_the_guider() -> None:
    graph = build_t2i_graph(V2, caption="a", loras=(("one", 0.5), ("two", 1.0)), **SIZE)
    first = {"model": ["1", 0], "lora_name": "one", "strength_model": 0.5}
    assert graph["20"]["inputs"] == first
    assert graph["21"]["inputs"]["model"] == ["20", 0]
    assert graph["6"]["inputs"]["model"] == ["21", 0]
    with pytest.raises(Ideogram46ProfileError, match="at most 0"):
        build_t2i_graph(V1, caption="a", loras=(("one", 1.0),), **SIZE)


def test_the_count_a_repeat_and_an_unproven_file_are_refused() -> None:
    def problems(prompt, resolver=fits):
        return " ".join(ideogram46_lora_selection(V2, prompt, resolver)[0])

    assert problems("a <lora:x:0.8>") == ""
    assert "more than once" in problems("a <lora:x:0.8> <lora:X:0.5>")
    assert "at most 3" in problems("a " + " ".join(f"<lora:n{i}:1>" for i in range(4)))
    assert "x" in problems("a <lora:x:1>", lambda name: unavailable_decision(name, "unknown"))
    assert ideogram46_lora_selection(V1, "a <lora:x:1>", fits) == ([], (), ())


def test_an_unfit_lora_is_refused_before_queueing_and_old_jobs_still_take_none() -> None:
    assert profile_prompt_refusal(V2, "a <lora:x:1>", fits) is None
    assert "x" in str(profile_prompt_refusal(V2, "a <lora:x:1>", flux))
    assert "no LoRA tags" in str(profile_prompt_refusal(V1, "a <lora:x:1>", fits))
    fields = {
        "backend_options": OPTIONS,
        "base_model": V2.model_name,
        "positive_prompt": "a <lora:nope:1>",
        "lora_tags": [],
        "source": None,
    }
    with pytest.raises(Ideogram46ProfileError, match="nope"):
        refuse_unproven_loras(SimpleNamespace(**fields))
    fields["lora_tags"] = [SimpleNamespace(name="nope", weight=1.0)]
    validate_ideogram46_njr(SimpleNamespace(**fields), ["txt2img"])
    fields["backend_options"] = {
        "image": {"backend_id": "comfyui", "model_profile": V1.reference()}
    }
    with pytest.raises(Ideogram46ProfileError, match="LoRAs"):
        validate_ideogram46_njr(SimpleNamespace(**fields), ["txt2img"])


def test_the_picker_lists_only_files_that_fit() -> None:
    records = {
        "four": _record("Ideogram 4"),
        "four-six": _record("Ideogram 4.6"),
        "flux": _record("Flux.1 D"),
        "silent": _record(""),
    }
    files = [resource(name, record=record) for name, record in records.items()]
    assert menu_loras(files, policy_for_profile(V2))[0] == ["four", "four-six"]


def test_the_job_runs_with_its_lora_and_records_it(tmp_path) -> None:
    client = TwoStepClient(info=lora_info("sub\\style.safetensors"))
    backend, _ = lora_backend(tmp_path, client, write_lora(tmp_path / "l", 4608, KEY))
    result = backend.execute(
        Pipeline(), request(tmp_path, prompt="A lantern, <lora:style:0.8>", backend_options=OPTIONS)
    )
    magic, picture = (payload["prompt"] for payload in client.payloads)
    assert magic["7"]["inputs"]["prompt"] == "A lantern"
    assert "<lora" not in str(picture)
    assert picture["20"]["inputs"]["lora_name"] == "sub\\style.safetensors"
    assert picture["20"]["inputs"]["strength_model"] == 0.8
    image = Path(result.primary_path)
    stored = json.loads(
        (image.parent / "manifests" / f"{image.stem}.json").read_text(encoding="utf-8")
    )
    [lora] = stored["comfy_ideogram46"]["loras"]
    assert (lora["requested"], lora["weight"], lora["sha256"]) == ("style", 0.8, "a" * 64)


@pytest.mark.parametrize(
    ("prompt", "width", "listed", "error", "match"),
    [
        ("a <lora:style:1>", 3072, True, Ideogram46ProfileError, "3072 wide"),
        ("<lora:style:1>", 4608, True, Ideogram46ProfileError, "needs a prompt"),
        ("a <lora:style:1>", 4608, False, ComfyImageUnavailable, "does not list the LoRA"),
    ],
)
def test_a_lora_that_cannot_load_stops_the_job(
    tmp_path, prompt, width, listed, error, match
) -> None:
    client = TwoStepClient(info=lora_info(*(["sub/style.safetensors"] if listed else [])))
    backend, _ = lora_backend(tmp_path, client, write_lora(tmp_path / "l", width, KEY))
    with pytest.raises(error, match=match):
        backend.execute(Pipeline(), request(tmp_path, prompt=prompt, backend_options=OPTIONS))
    assert client.payloads == []
