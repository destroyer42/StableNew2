"""QWEN-EDIT-APP: one picture changed by Qwen Image Edit 2511 on ComfyUI (no ComfyUI, GPU or model)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.qwen_edit_job import prepare_qwen_edit
from src.image_backends import comfy_qwen_edit as qwen
from src.image_backends.comfy_ideogram46_edit import IDEOGRAM46_EDIT_METADATA_KEY
from src.image_backends.comfy_qwen_edit import (
    QWEN_EDIT_GRAPH,
    QWEN_EDIT_METADATA_KEY,
    QWEN_EDIT_PROFILE,
    QWEN_EDIT_SOURCE_KEY,
    QwenEditProfileError,
    build_edit_graph,
    edit_template,
)
from src.image_backends.exact_model_profile import resolve_model_profile, validate_profile_njr
from src.image_backends.forge_klein_profile import KLEIN_EDIT_METADATA_KEY
from src.image_backends.model_policy import policy_for_profile
from src.image_backends.operation_compatibility import require_njr_operation
from src.image_backends.qwen_edit_graph import SAVE_NODE_ID, graph_digest
from src.pipeline.image_admission import require_image_admission
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.reprocess_builder import ReprocessJobBuilder, ReprocessSourceItem
from tests.helpers.comfy_image_fakes import (
    FakeComfyClient,
    Pipeline,
    Token,
    history_done,
    system_stats,
)
from tests.image_backends.test_comfy_ideogram46_profile import make_backend

pytestmark = pytest.mark.usefixtures("isolated_cwd")

INSTRUCTION = "make the bicycle red"
REAL_FILES_PROBLEM = qwen.qwen_edit_files_problem
#: The graph of the scored comparison with no picture, words or seed filled in. A change here is another edit.
GRAPH_SHA256 = "7092cf2a17c0d10d45c0e28278de7d1b50667dcebd3a9c26817a5349c464eb0b"


@pytest.fixture(autouse=True)
def files(monkeypatch: pytest.MonkeyPatch) -> dict[str, str | None]:
    """What ComfyUI is said to lack: nothing, until a test says otherwise."""

    said: dict[str, str | None] = {"problem": None}
    monkeypatch.setattr(qwen, "qwen_edit_files_problem", lambda *_a: said["problem"])
    return said


def picture(path: Path, size: tuple[int, int] = (768, 1024), color: str = "red") -> Path:
    Image.new("RGB", size, color).save(path)
    return path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def item(source: Path, prompt: str = INSTRUCTION, **metadata: Any) -> ReprocessSourceItem:
    return ReprocessSourceItem(
        input_image_path=str(source),
        prompt=prompt,
        negative_prompt="the source's own negative",
        model="sdxl",
        config={"steps": 40, "loras": [{"name": "x", "weight": 1}]},
        metadata={QWEN_EDIT_METADATA_KEY: True, **metadata},
    )


def build(tmp_path: Path, *items: ReprocessSourceItem, stages: tuple[str, ...] = ("img2img",)):
    return (
        ReprocessJobBuilder()
        .build_grouped_reprocess_jobs(
            items=list(items), stages=list(stages), output_dir=str(tmp_path / "out"), batch_size=4
        )
        .jobs
    )


def node_info() -> dict[str, Any]:
    info: dict[str, Any] = {
        kind: {"input": {"required": {}}} for kind in QWEN_EDIT_GRAPH.required_node_classes
    }
    for kind, name, asset in (
        ("UNETLoader", "unet_name", QWEN_EDIT_PROFILE.diffusion_model),
        ("LoraLoaderModelOnly", "lora_name", QWEN_EDIT_PROFILE.step_lora),
        ("CLIPLoader", "clip_name", QWEN_EDIT_PROFILE.text_encoder),
        ("VAELoader", "vae_name", QWEN_EDIT_PROFILE.vae),
    ):
        info[kind]["input"]["required"][name] = [[asset.filename], {}]
    info["CLIPLoader"]["input"]["required"]["type"] = [["qwen_image"], {}]
    info["KSampler"]["input"]["required"].update(
        sampler_name=[["euler"], {}], scheduler=[["simple"], {}]
    )
    return info


class EditClient(FakeComfyClient):
    """Stores uploads by name and answers from the graph's own save node, as ComfyUI does."""

    def __init__(self, **changes: Any) -> None:
        super().__init__(
            **{"info": node_info(), "stats": system_stats(), "image_size": (768, 1024), **changes}
        )
        self.uploads: dict[str, bytes] = {}

    def upload_image(self, path: Path, *, expected_sha256: str | None = None) -> dict[str, Any]:
        data = Path(path).read_bytes()
        assert hashlib.sha256(data).hexdigest() == expected_sha256
        self.uploads[Path(path).name] = data
        return {"name": Path(path).name, "subfolder": "", "type": "input"}

    def get_history(self, prompt_id: str) -> dict:
        done = history_done(prompt_id)
        [output] = done[prompt_id]["outputs"].values()
        done[prompt_id]["outputs"] = {SAVE_NODE_ID: output}
        return done


def run(
    tmp_path: Path, njr: Any, client: EditClient, *, installed: bool = True, cancelled: bool = False
) -> dict[str, Any]:
    """The runner's own request building, with the ComfyUI client replaced."""

    backend, _ = make_backend(tmp_path, client, installed=installed)
    backend.validate_njr_intent(njr, ["img2img"])
    result = PipelineRunner._execute_image_backend(
        SimpleNamespace(  # type: ignore[arg-type]
            _image_backends=SimpleNamespace(get=lambda _id: backend), _pipeline=Pipeline()
        ),
        backend_id="comfyui",
        stage_name="img2img",
        njr=njr,
        stage_config=PipelineRunner._stage_config_for_njr(njr, "img2img"),
        run_dir=tmp_path / "run",
        input_image_path=Path(njr.input_image_paths[0]),
        image_name="img2img_p01",
        prompt=njr.positive_prompt,
        negative_prompt=njr.negative_prompt,
        cancel_token=Token(cancelled),
        selected_model=PipelineRunner._selected_stage_model("img2img", {}, njr=njr),
        selected_vae=None,
    )
    assert result is not None
    return result


# -- the graph -----------------------------------------------------------------------------------------------------


def test_the_app_builds_the_graph_that_was_scored() -> None:
    """The screen that made the scored pictures and the app agree node for node, files and settings included."""

    from tools.qualification.ident_screen import graphs as graphs_mod
    from tools.qualification.ident_screen import plan as plan_mod

    plan = plan_mod.load_plan()
    models, size = plan["models"], plan["recipe"]
    job = plan_mod.jobs_of(plan, "Q1")[0]  # the arm with one picture
    [image] = plan_mod.input_names(plan, job)
    app = build_edit_graph(
        QWEN_EDIT_PROFILE,
        prompt=plan_mod.prompt_for(plan, job),
        image=image,
        width=size["width"],
        height=size["height"],
        seed=job.seed,
        filename_prefix=graphs_mod.prefix_for(job),
    )
    assert app == graphs_mod.build_graph(plan, job)
    pinned = {(models[key]["filename"], models[key]["sha256"]) for key in models if "qwen" in key}
    assert {(asset.filename, asset.sha256) for asset in QWEN_EDIT_PROFILE.assets} <= pinned


def test_the_graph_hash_is_pinned() -> None:
    assert graph_digest(edit_template(QWEN_EDIT_PROFILE)) == GRAPH_SHA256
    assert GRAPH_SHA256 in json.dumps(QWEN_EDIT_GRAPH.reference())


def test_the_policy_is_one_fixed_edit() -> None:
    policy = policy_for_profile(QWEN_EDIT_PROFILE)
    assert policy.stages == ("img2img",) and policy.modes == ("single_reference_edit",)
    assert (
        resolve_model_profile({"image": {"model_profile": QWEN_EDIT_PROFILE.reference()}})
        is QWEN_EDIT_PROFILE
    )
    changed = {**QWEN_EDIT_PROFILE.reference(), "fingerprint": "0" * 64}
    with pytest.raises(ValueError):
        resolve_model_profile({"image": {"backend_id": "comfyui", "model_profile": changed}})


# -- the job -------------------------------------------------------------------------------------------------------


def test_one_picture_becomes_one_frozen_job(tmp_path: Path) -> None:
    source = picture(tmp_path / "source.png", (840, 1220))
    [job] = build(tmp_path, item(source))

    assert job.positive_prompt == INSTRUCTION and job.negative_prompt == ""
    assert list(job.input_image_paths) == [str(source)]
    assert list(job.stage_chain_labels) == ["img2img"]
    assert job.backend_options["image"]["backend_id"] == "comfyui"
    assert job.backend_options["image"]["model_profile"] == QWEN_EDIT_PROFILE.reference()
    stage = PipelineRunner._stage_config_for_njr(job, "img2img")
    frozen = {**stage, **(stage.get("extra") or {})}[QWEN_EDIT_SOURCE_KEY]
    assert dict(frozen) == {
        "path": str(source),
        "sha256": sha(source),
        "width": 840,
        "height": 1220,
    }
    [recorded] = job.extra_metadata["reprocess"]["source_items"]
    said = recorded["metadata"][QWEN_EDIT_METADATA_KEY]
    assert (said["output_width"], said["output_height"]) == (832, 1216)
    assert dict(said["files"]) == {a.filename: a.sha256 for a in QWEN_EDIT_PROFILE.assets}
    assert dict(said["graph"]) == QWEN_EDIT_GRAPH.reference()
    validate_profile_njr(job)
    require_njr_operation(job)
    require_image_admission(job)


@pytest.mark.parametrize("size", [(4000, 3000), (1536, 1024), (1600, 640), (200, 900)])
def test_a_picture_outside_the_sizes_is_refused_before_a_job_exists(tmp_path: Path, size) -> None:
    with pytest.raises(QwenEditProfileError, match=f"is {size[0]}x{size[1]};.*megapixels"):
        build(tmp_path, item(picture(tmp_path / "big.png", size)))


@pytest.mark.parametrize(
    ("changes", "stages", "message"),
    [
        ({"prompt": "  "}, ("img2img",), "Describe the edit"),
        ({"prompt": "<lora:x:1> red"}, ("img2img",), "LoRA"),
        ({KLEIN_EDIT_METADATA_KEY: True}, ("img2img",), "Choose one edit"),
        ({IDEOGRAM46_EDIT_METADATA_KEY: True}, ("img2img",), "Choose one edit"),
        ({}, ("img2img", "upscale"), "img2img only"),
    ],
)
def test_what_an_edit_does_not_take_is_refused(tmp_path: Path, changes, stages, message) -> None:
    with pytest.raises(QwenEditProfileError, match=message):
        build(tmp_path, item(picture(tmp_path / "s.png"), **changes), stages=stages)


def test_missing_files_refuse_the_job_and_the_queue(tmp_path: Path, files) -> None:
    source = picture(tmp_path / "source.png")
    [job] = build(tmp_path, item(source))
    files["problem"] = "ComfyUI does not have these Qwen edit files: the VAE x.safetensors."
    with pytest.raises(QwenEditProfileError, match="the VAE x.safetensors"):
        build(tmp_path, item(source))
    with pytest.raises(QwenEditProfileError, match="the VAE x.safetensors"):
        require_image_admission(job)


def test_the_file_check_names_what_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(qwen, "comfy_model_folders", lambda kinds=(): asked.extend(kinds) or {})
    said = REAL_FILES_PROBLEM()
    assert said is not None and all(a.filename in said for a in QWEN_EDIT_PROFILE.assets)
    assert "loras" in asked  # without it the step LoRA is always missing


def test_a_picture_changed_after_preview_is_refused_at_the_queue(tmp_path: Path) -> None:
    source = picture(tmp_path / "source.png")
    [job] = build(tmp_path, item(source))
    picture(source, color="blue")
    with pytest.raises(QwenEditProfileError, match="changed after the edit was made"):
        require_image_admission(job)


def test_any_part_of_the_app_can_make_the_job_with_one_call(tmp_path: Path) -> None:
    controller = SimpleNamespace(extract_reprocess_baseline=lambda _path: {"model": "sdxl"})
    fine = prepare_qwen_edit(
        controller, picture(tmp_path / "fine.png"), INSTRUCTION, metadata={"walkthrough": "one"}
    )
    [job] = fine.jobs
    assert not fine.blocked and job.positive_prompt == INSTRUCTION
    assert job.extra_metadata["walkthrough"] == "one"
    big = prepare_qwen_edit(controller, picture(tmp_path / "big.png", (3000, 3000)), INSTRUCTION)
    assert not big.jobs and big.blocked[0].error.startswith("The picture to edit is 3000x3000;")


def with_setting(tmp_path: Path) -> tuple[Path, Path, Any]:
    person, place = (
        picture(tmp_path / "person.png"),
        picture(tmp_path / "place.png", (900, 500), "green"),
    )
    [job] = build(
        tmp_path, item(person, **{QWEN_EDIT_METADATA_KEY: {"setting_picture": str(place)}})
    )
    return person, place, job


def test_a_setting_is_the_first_picture_and_the_person_the_second(tmp_path: Path) -> None:
    """The order of the rated composed stills; the job's source and size stay the person picture's."""

    person, place, job = with_setting(tmp_path)
    assert [Path(p) for p in job.input_image_paths] == [person]
    frozen = qwen.edit_setting_from_njr(job)
    assert frozen is not None and frozen.sha256 == sha(place)

    client = EditClient()
    run(tmp_path, job, client)
    graph = client.payloads[0]["prompt"]
    shown = {
        key: hashlib.sha256(client.uploads[node["inputs"]["image"]]).hexdigest()
        for key, node in graph.items()
        if node["class_type"] == "LoadImage"
    }
    encode = next(
        n["inputs"]
        for n in graph.values()
        if n["inputs"].get("image2") and n["inputs"].get("prompt")
    )
    names = [encode[slot][0] for slot in ("image1", "image2")]
    seen = []
    for name in names:  # through the scaling nodes back to the file
        while graph[name]["class_type"] != "LoadImage":
            name = graph[name]["inputs"]["image"][0]
        seen.append(shown[name])
    assert seen == [sha(place), sha(person)]


def test_a_setting_that_changed_or_is_missing_is_refused(tmp_path: Path) -> None:
    _person, place, job = with_setting(tmp_path)
    picture(place, color="blue")
    with pytest.raises(QwenEditProfileError, match="setting picture changed"):
        require_image_admission(job)
    controller = SimpleNamespace(extract_reprocess_baseline=lambda _path: {"model": "sdxl"})
    gone = prepare_qwen_edit(
        controller, picture(tmp_path / "p.png"), INSTRUCTION, setting=tmp_path / "gone.png"
    )
    assert not gone.jobs and "setting picture was not found" in gone.blocked[0].error


# -- the run -------------------------------------------------------------------------------------------------------


def test_a_run_sends_the_scored_graph_and_records_what_ran(tmp_path: Path) -> None:
    source = picture(tmp_path / "source.png", (780, 1030))
    [job] = build(tmp_path, item(source))
    client = EditClient()
    result = run(tmp_path, job, client)

    [payload] = client.payloads
    [name] = client.uploads
    assert client.uploads[name] == source.read_bytes()
    graph = payload["prompt"]
    assert graph == build_edit_graph(
        QWEN_EDIT_PROFILE,
        prompt=INSTRUCTION,
        image=name,
        width=768,
        height=1024,
        seed=result["seed"],
        filename_prefix=graph[SAVE_NODE_ID]["inputs"]["filename_prefix"],
    )
    ran = result["comfy_qwen_edit"]
    assert ran["submitted_graph_sha256"] == graph_digest(graph)
    assert ran["graph"] == QWEN_EDIT_GRAPH.reference()
    assert ran["source"]["sha256"] == sha(source)
    assert result["model_identity"]["files"] == {
        a.filename: a.sha256 for a in QWEN_EDIT_PROFILE.assets
    }
    assert result["final_prompt"] == INSTRUCTION and result["input_image"] == str(source)
    with Image.open(result["path"]) as made:
        assert made.size == (768, 1024)


def test_a_replay_with_the_same_seed_sends_the_same_request(tmp_path: Path) -> None:
    [job] = build(tmp_path, item(picture(tmp_path / "source.png")))
    job = replace(job, provenance=replace(job.provenance, seed=4242))
    graphs = []
    for _ in range(2):
        client = EditClient()
        run(tmp_path, job, client)
        graphs.append(client.payloads[0]["prompt"])
    assert graphs[0] == graphs[1]
    assert 4242 in [node["inputs"].get("seed") for node in graphs[0].values()]


@pytest.mark.parametrize(
    ("client", "options", "message"),
    [
        (lambda: EditClient(), {"installed": False}, "is not installed"),
        (lambda: EditClient(info={"KSampler": {}}), {}, "cannot run on this ComfyUI"),
    ],
)
def test_what_cannot_run_sends_nothing(tmp_path: Path, client, options, message) -> None:
    [job] = build(tmp_path, item(picture(tmp_path / "source.png")))
    fake = client()
    with pytest.raises(Exception, match=message):
        run(tmp_path, job, fake, **options)
    assert fake.payloads == [] and fake.uploads == {}


def test_a_cancelled_or_changed_edit_sends_nothing(tmp_path: Path) -> None:
    source = picture(tmp_path / "source.png")
    [job] = build(tmp_path, item(source))
    client = EditClient()
    with pytest.raises(Exception, match="[Cc]ancelled"):
        run(tmp_path, job, client, cancelled=True)
    picture(source, color="blue")
    with pytest.raises(Exception, match="changed after the edit was made"):
        run(tmp_path, job, client)
    assert client.payloads == []
