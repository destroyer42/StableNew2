"""IMG-IDEOGRAM46: the Ideogram 4.6 dev (int8) Comfy profile, its frozen graphs, caption step, routing and backend leg.

Everything runs against in-memory fakes: no model, no ComfyUI, no GPU."""

from __future__ import annotations

import json
import random
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.image_backends import ImageExecutionRequest, model_backend_routing
from src.image_backends.comfy_ideogram46_graphs import (
    CAPTION_NODE_ID,
    IDEOGRAM46_MAGIC,
    IDEOGRAM46_T2I,
    MAGIC_NODE_CLASSES,
    SAVE_NODE_ID,
    T2I_NODE_CLASSES,
    build_magic_graph,
    build_t2i_graph,
    caption_from_history,
    check_ideogram46_installation,
)
from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_PROFILE_V1 as P,
)
from src.image_backends.comfy_ideogram46_profile import (
    LATEST_IDEOGRAM46_PROFILE as LATEST,
)
from src.image_backends.comfy_ideogram46_profile import (
    Ideogram46ProfileError,
    ideogram46_profile_for_model,
    ideogram46_profile_for_reference,
    resolve_ideogram46_plan,
    validate_ideogram46_config,
    validate_ideogram46_njr,
)
from src.image_backends.comfy_image_backend import ComfyImageBackend, ComfyImageUnavailable
from src.image_backends.comfy_image_readiness import ComfyInstallationStatus
from src.image_backends.diffusers_ideogram4_profile import (
    IDEOGRAM4_PROFILE_LATEST,
    IDEOGRAM4_PROFILE_V1,
)
from src.image_backends.exact_model_profile import (
    model_profile_for_model,
    resolve_model_profile,
    validate_profile_njr,
)
from src.image_backends.model_policy import resolve_model_policy
from tests.helpers.comfy_image_fakes import (
    FakeComfyClient,
    FakeManager,
    FakeTransition,
    Pipeline,
    Token,
    history_done,
    system_stats,
)

pytestmark = pytest.mark.usefixtures("isolated_cwd")

AUTHORED = {
    "high_level_description": "A blue teapot.",
    "style_description": {
        "aesthetics": "calm",
        "lighting": "soft",
        "photo": "50mm",
        "medium": "photograph",
        "color_palette": ["#2F5D8A"],
    },
    "compositional_deconstruction": {
        "background": "A wall.",
        "elements": [{"type": "obj", "bbox": [0, 0, 500, 500], "desc": "A teapot."}],
    },
}
WRITTEN = '{"high_level_description": "written by the prompt writer"}'


def options() -> dict[str, Any]:
    return {"image": {"backend_id": "comfyui", "model_profile": P.reference()}}


def object_info(*, missing_class: str = "", drop_lora: bool = False) -> dict[str, Any]:
    info: dict[str, Any] = {
        name: {"input": {"required": {}}}
        for name in (*T2I_NODE_CLASSES, *MAGIC_NODE_CLASSES)
        if name != missing_class
    }
    info["UNETLoader"]["input"]["required"] = {"unet_name": [[P.model_name]]}
    info["CLIPLoader"]["input"]["required"] = {
        "clip_name": [[P.text_encoder.filename]],
        "type": [["qwen_image", "ideogram4"]],
    }
    info["VAELoader"]["input"]["required"] = {"vae_name": [[P.vae.filename]]}
    info["LoraLoader"]["input"]["required"] = {
        "lora_name": [[] if drop_lora else [P.magic_lora.filename]]
    }
    return info


class TwoStepClient(FakeComfyClient):
    """Answers the prompt writer's request with a caption and the picture request with one image."""

    def __init__(
        self, *, caption: str | None = WRITTEN, size: tuple[int, int] = (1024, 1024), **kw
    ):
        super().__init__(image_size=size, **kw)
        self.caption = caption

    def get_history(self, prompt_id: str) -> dict:
        graph = next(p["prompt"] for p in self.payloads if p["prompt_id"] == prompt_id)
        if "7" in graph and graph["7"]["class_type"] == "Ideogram46MagicPrompt":
            text = [] if self.caption is None else [self.caption]
            return {
                prompt_id: {
                    "status": {"status_str": "success", "completed": True},
                    "outputs": {CAPTION_NODE_ID: {"text": text}},
                }
            }
        return history_done(prompt_id)


def make_backend(tmp_path: Path, client: FakeComfyClient, *, installed: bool = True):
    ticks = iter(range(0, 1_000_000))
    jobs = tmp_path / "jobs"
    jobs.mkdir(exist_ok=True)
    status = (
        ComfyInstallationStatus(True, (), {"x": "y"}, sha256_verified=True)
        if installed
        else ComfyInstallationStatus(False, (f"Model missing: {P.model_name}",))
    )
    manager = FakeManager()
    backend = ComfyImageBackend(
        transition=FakeTransition(),
        process_manager=manager,
        client_factory=lambda base_url: client,
        installation=lambda profile, **_: status,
        clock=lambda: float(next(ticks)),
        sleep=lambda seconds: None,
        rng=random.Random(5),
        temp_root=str(jobs),
        poll_seconds=0,
    )
    return backend, manager


def request(tmp_path: Path, **changes: Any) -> ImageExecutionRequest:
    values: dict[str, Any] = {
        "backend_id": "comfyui",
        "stage_name": "txt2img",
        "stage_config": {"model": P.model_name, "steps": P.steps},
        "output_dir": tmp_path / "run" / "txt2img",
        "image_name": "txt2img_p01",
        "prompt": "A paper lantern floating on a lake.",
        "selected_model": P.model_name,
        "steps": P.steps,
        "width": 1024,
        "height": 1024,
        "seed": 77,
        "image_count": 1,
        "job_id": "job-i46",
        "backend_options": options(),
        "cancel_token": Token(),
    }
    values.update(changes)
    return ImageExecutionRequest(**values)


# -- profile and graphs --------------------------------------------------------------------------------------------


def test_profile_pins_files_sizes_and_the_trial_values() -> None:
    assert P.reference() == {"id": "ideogram_46_dev_int8_comfy", "version": 1}
    assert P.backend_id == "comfyui" and P.steps == 12 and P.cfg_scale == 1.0
    assert P.revision == "d93b2476272e07ca999f8931ed950b7d8691c2ac"
    assert [(a.filename, a.size) for a in (*P.assets, *P.caption_assets)] == [
        ("ideogram_4.6_int8_convrot.safetensors", 9_588_217_306),
        ("qwen3vl_8b_int8_convrot.safetensors", 9_350_798_360),
        ("flux2-vae.safetensors", 336_211_292),
        ("qwen3vl_8b_ideogram_4.6_magic_prompt_lora_bf16.safetensors", 840_052_936),
    ]
    assert all(len(a.sha256) == 64 for a in (*P.assets, *P.caption_assets))
    assert P.geometries[0] == (1024, 1024) and (1536, 1536) in P.geometries
    assert not P.supports_negative_prompt and P.modes == ("txt2img",) and P.max_loras == 0
    assert "US$1M" in P.licence


def test_t2i_graph_is_the_trial_graph_with_the_caption_unchanged() -> None:
    graph = build_t2i_graph(
        P, caption=WRITTEN, width=896, height=1152, seed=9, filename_prefix="stablenew/j/n"
    )
    kinds = {node["class_type"] for node in graph.values()}
    assert kinds == set(T2I_NODE_CLASSES)
    assert graph["2"]["inputs"]["type"] == "ideogram4"
    assert graph["5"]["inputs"]["text"] == WRITTEN
    assert graph["10"]["inputs"] == {
        "steps": 12, "width": 896, "height": 1152, "mu": 1.25, "std": 2.25, "alpha": 0.25
    }  # fmt: skip
    assert graph["11"]["inputs"] == {"width": 896, "height": 1152, "batch_size": 1}
    assert graph["8"]["inputs"]["noise_seed"] == 9
    assert graph[SAVE_NODE_ID]["inputs"]["filename_prefix"] == "stablenew/j/n"
    assert "negative" not in json.dumps(graph) and "cfg" not in json.dumps(graph)


def test_magic_graph_loads_the_lora_on_the_text_encoder_only() -> None:
    graph = build_magic_graph(P, prompt="a lantern", width=1024, height=1024, seed=3)
    lora = graph["4"]["inputs"]
    assert lora["lora_name"] == P.magic_lora.filename
    assert (lora["strength_model"], lora["strength_clip"]) == (0, 1)
    magic = graph["7"]["inputs"]
    assert magic["clip"] == ["4", 1] and magic["prompt"] == "a lantern" and magic["seed"] == 3
    assert (magic["max_length"], magic["temperature"], magic["top_k"], magic["top_p"]) == (
        2048, 0.7, 20, 0.8
    )  # fmt: skip
    assert graph[CAPTION_NODE_ID]["class_type"] == "PreviewAny"


def test_frozen_graph_hashes_are_pinned() -> None:
    assert (
        IDEOGRAM46_T2I.template_sha256
        == "b9e4e089288c6b205b6cf6cfe2c676ef4b4302aa0e77aa18f5b4853ae36d7e92"
    )
    assert (
        IDEOGRAM46_MAGIC.template_sha256
        == "3b6e91117a1da3ee06343f2f708b5e405006eab904620f72d97eea03b86a4fdc"
    )


def test_pinned_graph_hashes_match_the_built_graphs() -> None:
    from src.image_backends.comfy_ideogram46_graphs import _template
    from src.image_backends.comfy_ideogram46_profile import IDEOGRAM46_PROFILE_V1

    assert _template(IDEOGRAM46_PROFILE_V1) == {
        "t2i": IDEOGRAM46_T2I.template_sha256,
        "magic": IDEOGRAM46_MAGIC.template_sha256,
    }


# -- references, routing, policy -----------------------------------------------------------------------------------


def test_references_names_and_routing() -> None:
    assert ideogram46_profile_for_reference(P.reference()) is P
    assert ideogram46_profile_for_reference({"id": "other", "version": 1}) is None
    with pytest.raises(Ideogram46ProfileError):
        ideogram46_profile_for_reference({"id": P.profile_id, "version": 99})
    assert ideogram46_profile_for_model(P.model_name.upper()) is LATEST
    assert ideogram46_profile_for_model(IDEOGRAM4_PROFILE_V1.model_name) is None
    assert model_profile_for_model(P.model_name) == LATEST.reference()
    assert resolve_model_profile(options()) is P
    assert model_backend_routing.required_backend_for_model(P.model_name) == "comfyui"
    assert (
        model_backend_routing.required_backend_for_model(IDEOGRAM4_PROFILE_V1.model_name)
        == IDEOGRAM4_PROFILE_V1.backend_id
    )


def test_policy_is_fixed_txt2img_on_comfy_and_shows_the_licence() -> None:
    policy = resolve_model_policy(P.model_name)
    assert policy.required_backend == "comfyui" and policy.profile_ref == LATEST.reference()
    assert "US$1M" in policy.note and "prompt writer" in policy.note


def test_the_new_profile_is_offered_before_ideogram_4() -> None:
    names = [offer.__name__ for offer in model_backend_routing._OFFERS]
    assert names.index("_ideogram46_offers") < names.index("_ideogram4_offers")


def test_the_old_ideogram_4_profile_is_unchanged() -> None:
    assert IDEOGRAM4_PROFILE_V1.reference() == {"id": "ideogram4_nf4_diffusers", "version": 1}
    assert (
        model_profile_for_model(IDEOGRAM4_PROFILE_V1.model_name)
        == IDEOGRAM4_PROFILE_LATEST.reference()
    )


# -- validation ----------------------------------------------------------------------------------------------------


def test_validation_refuses_what_the_envelope_excludes() -> None:
    validate_ideogram46_config(P, {"width": 1024, "height": 1024, "steps": 12})
    with pytest.raises(Ideogram46ProfileError, match="negative"):
        validate_ideogram46_config(P, {}, negative="blurry")
    with pytest.raises(Ideogram46ProfileError, match="size 1000x1000 is not supported"):
        validate_ideogram46_config(P, {"width": 1000, "height": 1000})
    with pytest.raises(Ideogram46ProfileError, match="12 steps"):
        validate_ideogram46_config(P, {"steps": 30})
    with pytest.raises(Ideogram46ProfileError, match="does not support"):
        validate_ideogram46_config(P, {"enable_hr": True})
    with pytest.raises(Ideogram46ProfileError, match="exact model"):
        validate_ideogram46_config(P, {}, model_name="something.safetensors")


def test_plan_picks_a_seed_and_the_default_size() -> None:
    plan = resolve_ideogram46_plan(P, width=None, height=None, seed=-1, rng=random.Random(1))
    assert (plan.width, plan.height) == (1024, 1024) and plan.requested_seed is None
    assert resolve_ideogram46_plan(P, width=1536, height=1536, seed=5).seed == 5
    with pytest.raises(Ideogram46ProfileError):
        resolve_ideogram46_plan(P, width=1024, height=1024, seed=1, images=2)


def test_njr_admission_needs_the_frozen_profile_txt2img_and_nothing_else() -> None:
    def njr(**changes: Any) -> SimpleNamespace:
        base = {
            "backend_options": options(),
            "base_model": P.model_name,
            "lora_tags": [],
            "negative_prompt": "",
            "input_image_paths": [],
        }
        return SimpleNamespace(**{**base, **changes})

    validate_ideogram46_njr(njr(), ["txt2img"])
    validate_profile_njr(
        njr(
            positive_prompt="x",
            source=None,
            stage_chain=[SimpleNamespace(stage_type="txt2img", enabled=True)],
        )
    )
    with pytest.raises(Ideogram46ProfileError, match="only txt2img"):
        validate_ideogram46_njr(njr(), ["txt2img", "adetailer"])
    with pytest.raises(Ideogram46ProfileError, match="LoRAs"):
        validate_ideogram46_njr(njr(lora_tags=[object()]), ["txt2img"])
    with pytest.raises(Ideogram46ProfileError, match="negative"):
        validate_ideogram46_njr(njr(negative_prompt="no"), ["txt2img"])
    with pytest.raises(Ideogram46ProfileError, match="frozen profile"):
        validate_ideogram46_njr(njr(backend_options={}), ["txt2img"])
    validate_ideogram46_njr(SimpleNamespace(backend_options={}, base_model="x.safetensors"), [])


# -- install check ---------------------------------------------------------------------------------------------


def test_installation_check_names_missing_and_wrong_size_files(tmp_path: Path) -> None:
    folders = {
        "diffusion_models": [tmp_path / "d"],
        "text_encoders": [tmp_path / "t"],
        "vae": [tmp_path / "v"],
        "loras": [tmp_path / "l"],
    }
    for folder in folders.values():
        folder[0].mkdir()
    status = check_ideogram46_installation(P, folders=folders)
    assert not status.ready and len(status.problems) == 4
    (folders["vae"][0] / P.vae.filename).write_bytes(b"short")
    again = check_ideogram46_installation(P, folders=folders, include_caption=False)
    assert any("size mismatch" in problem for problem in again.problems)
    assert len(again.problems) == 3
    tiny = replace(
        P,
        diffusion_model=replace(P.diffusion_model, size=1, sha256="a"),
        text_encoder=replace(P.text_encoder, size=1, sha256="a"),
        vae=replace(P.vae, size=5, sha256="a"),
    )
    (folders["diffusion_models"][0] / P.model_name).write_bytes(b"x")
    (folders["text_encoders"][0] / P.text_encoder.filename).write_bytes(b"x")
    assert check_ideogram46_installation(tiny, folders=folders, include_caption=False).ready


# -- backend leg ------------------------------------------------------------------------------------------------


def test_plain_text_runs_the_prompt_writer_first_then_the_picture(tmp_path: Path) -> None:
    client = TwoStepClient(info=object_info(), stats=system_stats())
    backend, manager = make_backend(tmp_path, client)
    pipeline = Pipeline()
    result = backend.execute(pipeline, request(tmp_path))
    assert result is not None and result.primary_path
    magic, picture = [p["prompt"] for p in client.payloads]
    assert magic["7"]["class_type"] == "Ideogram46MagicPrompt"
    assert magic["7"]["inputs"]["prompt"] == "A paper lantern floating on a lake."
    assert picture["5"]["inputs"]["text"] == WRITTEN
    assert picture["8"]["inputs"]["noise_seed"] == 77
    assert Path(result.primary_path).is_file()
    meta = result.backend_metadata
    assert meta["model_profile"] == P.reference() and meta["graph"]["id"] == "ideogram_46_t2i"
    assert manager.stops == 1  # the owned runtime is released after the job


def test_an_authored_json_caption_skips_the_prompt_writer(tmp_path: Path) -> None:
    client = TwoStepClient(info=object_info(missing_class="Ideogram46MagicPrompt"))
    backend, _ = make_backend(tmp_path, client)
    backend.execute(Pipeline(), request(tmp_path, prompt=json.dumps(AUTHORED)))
    assert len(client.payloads) == 1
    assert client.payloads[0]["prompt"]["5"]["inputs"]["text"].startswith(
        '{"high_level_description"'
    )


def test_a_broken_authored_caption_is_refused_before_anything_runs(tmp_path: Path) -> None:
    client = TwoStepClient(info=object_info())
    backend, _ = make_backend(tmp_path, client)
    with pytest.raises(Ideogram46ProfileError, match="cannot run this prompt"):
        backend.execute(Pipeline(), request(tmp_path, prompt='{"nope": 1}'))
    assert client.payloads == []


@pytest.mark.parametrize(
    ("changes", "match"),
    [
        ({"negative_prompt": "blurry"}, "negative"),
        ({"width": 1000, "height": 1000}, "size 1000x1000 is not supported"),
        ({"stage_name": "img2img"}, "only txt2img"),
        ({"prompt": "  "}, "needs a prompt"),
        ({"selected_model": "other.safetensors"}, "exact model"),
    ],
)
def test_requests_outside_the_envelope_are_refused(tmp_path: Path, changes, match) -> None:
    client = TwoStepClient(info=object_info())
    backend, _ = make_backend(tmp_path, client)
    with pytest.raises(Ideogram46ProfileError, match=match):
        backend.execute(Pipeline(), request(tmp_path, **changes))
    assert client.payloads == []


def test_missing_files_nodes_or_lora_stop_the_job_before_queueing(tmp_path: Path) -> None:
    backend, _ = make_backend(tmp_path, TwoStepClient(info=object_info()), installed=False)
    with pytest.raises(ComfyImageUnavailable, match="not installed"):
        backend.execute(Pipeline(), request(tmp_path))
    for info, match in (
        (object_info(missing_class="Ideogram4Scheduler"), "Ideogram4Scheduler"),
        (object_info(drop_lora=True), "magic_prompt_lora"),
    ):
        client = TwoStepClient(info=info)
        backend, _ = make_backend(tmp_path, client)
        with pytest.raises(ComfyImageUnavailable, match=match):
            backend.execute(Pipeline(), request(tmp_path))
        assert client.payloads == []


def test_an_empty_prompt_writer_answer_fails_the_job_and_releases_the_runtime(
    tmp_path: Path,
) -> None:
    client = TwoStepClient(info=object_info(), caption=None)
    backend, manager = make_backend(tmp_path, client)
    with pytest.raises(Ideogram46ProfileError, match="no caption"):
        backend.execute(Pipeline(), request(tmp_path))
    assert len(client.payloads) == 1 and manager.stops == 1
    with pytest.raises(Ideogram46ProfileError):
        caption_from_history({"outputs": {}})


def test_njr_intent_validation_is_routed_to_the_4_6_leg(tmp_path: Path) -> None:
    backend, _ = make_backend(tmp_path, TwoStepClient(info=object_info()))
    njr = SimpleNamespace(
        backend_options=options(),
        base_model=P.model_name,
        positive_prompt="a lantern",
        negative_prompt="",
        lora_tags=[],
        input_image_paths=[],
    )
    backend.validate_njr_intent(njr, ["txt2img"])
    with pytest.raises(Ideogram46ProfileError):
        backend.validate_njr_intent(njr, ["txt2img", "upscale"])
