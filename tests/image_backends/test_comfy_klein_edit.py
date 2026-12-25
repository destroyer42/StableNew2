"""COMFY-KLEIN-EDIT part 2: a Klein 4B edit on ComfyUI from one or two reference pictures (no ComfyUI, GPU or model)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.image_backends.comfy_klein_edit import (
    KLEIN_REFERENCES_KEY,
    MODE_TWO_REFERENCE_EDIT,
    runs_klein_edit,
)
from src.image_backends.comfy_klein_graphs import (
    EDIT_NODE_CLASSES,
    KLEIN_COMFY_EDIT,
    KLEIN_COMFY_T2I,
    build_edit_graph,
    build_t2i_graph,
    edit_graph_for,
    edit_template_sha256,
    graph_for_klein_comfy_profile,
)
from src.image_backends.comfy_klein_profile import (
    KLEIN_COMFY_EDIT_PROFILE,
    KLEIN_COMFY_PROFILE_V3,
    LATEST_KLEIN_COMFY_PROFILE,
    KleinComfyProfileError,
    klein_comfy_profile_for_reference,
)
from src.image_backends.comfy_klein_profile import KLEIN_COMFY_PROFILE_V4 as V4
from src.image_backends.exact_model_profile import validate_profile_intent, validate_profile_njr
from src.image_backends.forge_klein_profile import (
    KLEIN_EDIT_METADATA_KEY,
    KleinProfileError,
    klein_edit_config,
)
from src.image_backends.model_policy import policy_for_profile
from src.image_backends.operation_compatibility import (
    OperationNotSupportedError,
    OperationRequest,
    assess_operation,
    require_njr_operation,
)
from src.pipeline.image_admission import require_image_admission
from src.pipeline.image_engine_choice import followup_engine
from src.pipeline.klein_edit_reprocess import prepare_klein_edit_item
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.reprocess_builder import ReprocessJobBuilder, ReprocessSourceItem
from tests.helpers.comfy_image_fakes import FakeComfyClient, Pipeline, Token, system_stats
from tests.helpers.klein_comfy_files import install_klein_files
from tests.image_backends.test_comfy_klein_profile import make_backend, object_info

pytestmark = pytest.mark.usefixtures("isolated_cwd")


def picture(path: Path, size: tuple[int, int] = (768, 1024), color: str = "red") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def item(source: Path, request: Any, prompt: str = "Make the coat blue.") -> ReprocessSourceItem:
    return ReprocessSourceItem(
        input_image_path=str(source), prompt=prompt, metadata={KLEIN_EDIT_METADATA_KEY: request}
    )


def build(tmp_path: Path, *items: ReprocessSourceItem) -> list[Any]:
    plan = ReprocessJobBuilder().build_grouped_reprocess_jobs(
        items=list(items), stages=["img2img"], output_dir=str(tmp_path / "out"), batch_size=4
    )
    return plan.jobs


def comfy(second: Path | None = None) -> dict[str, Any]:
    return {"engine": "comfyui", **({"second_reference": str(second)} if second else {})}


class EditClient(FakeComfyClient):
    """Stores uploads the way ComfyUI does: one file per name."""

    def __init__(self, **kwargs: Any) -> None:
        info = object_info()
        info.update({name: {"input": {"required": {}}} for name in EDIT_NODE_CLASSES[-3:]})
        super().__init__(info=info, stats=system_stats(), **kwargs)
        self.uploads: dict[str, bytes] = {}

    def upload_image(self, path: Path, *, expected_sha256: str | None = None) -> dict[str, Any]:
        data = Path(path).read_bytes()
        assert hashlib.sha256(data).hexdigest() == expected_sha256
        self.uploads[Path(path).name] = data
        return {"name": Path(path).name, "subfolder": "", "type": "input"}


def run(tmp_path: Path, njr: Any, client: EditClient) -> dict[str, Any]:
    """The runner's own request building, with the ComfyUI client replaced."""

    backend, _ = make_backend(tmp_path, client)
    backend.validate_njr_intent(njr, ["img2img"])
    runner = SimpleNamespace(
        _image_backends=SimpleNamespace(get=lambda _id: backend), _pipeline=Pipeline()
    )
    source = Path(njr.input_image_paths[0])
    result = PipelineRunner._execute_image_backend(
        runner,  # type: ignore[arg-type]
        backend_id="comfyui",
        stage_name="img2img",
        njr=njr,
        stage_config=PipelineRunner._stage_config_for_njr(njr, "img2img"),
        run_dir=tmp_path / "run",
        input_image_path=source,
        image_name="img2img_p01",
        prompt=njr.positive_prompt,
        negative_prompt=njr.negative_prompt,
        cancel_token=Token(),
        selected_model=PipelineRunner._selected_stage_model("img2img", {}, njr=njr),
        selected_vae=None,
    )
    assert result is not None
    return result


# -- profile and graph ------------------------------------------------------------------------------------------------


def test_v4_is_v3_plus_editing_and_only_an_explicit_reference_reaches_it() -> None:
    assert LATEST_KLEIN_COMFY_PROFILE.max_references == 0
    assert klein_comfy_profile_for_reference(V4.reference()) is V4
    assert (V4.max_loras, V4.max_references) == (KLEIN_COMFY_PROFILE_V3.max_loras, 2)
    assert V4.modes == ("txt2img", "single_reference_edit", MODE_TWO_REFERENCE_EDIT)
    assert KLEIN_COMFY_PROFILE_V3.max_references == 0
    assert policy_for_profile(V4).stages == ("txt2img", "img2img")
    assert policy_for_profile(KLEIN_COMFY_PROFILE_V3).stages == ("txt2img",)
    assert graph_for_klein_comfy_profile(V4) is KLEIN_COMFY_T2I


def test_the_edit_graphs_chain_the_references_in_order_and_are_pinned() -> None:
    values: dict[str, Any] = {
        "prompt": "p",
        "width": 768,
        "height": 1024,
        "seed": 5,
        "filename_prefix": "x",
    }
    plain = build_t2i_graph(V4, **values)
    one = build_edit_graph(V4, **values, images=("a.png",))
    two = build_edit_graph(V4, **values, images=("a.png", "b.png"))

    assert one["20"] == {"class_type": "LoadImage", "inputs": {"image": "a.png"}}
    assert one["21"]["inputs"] == {"pixels": ["20", 0], "vae": ["3", 0]}
    assert one["22"]["inputs"] == {"conditioning": ["5", 0], "latent": ["21", 0]}
    assert one["6"]["inputs"]["conditioning"] == ["22", 0]
    assert two["23"]["inputs"]["image"] == "b.png"
    assert two["25"]["inputs"] == {"conditioning": ["22", 0], "latent": ["24", 0]}
    assert two["6"]["inputs"]["conditioning"] == ["25", 0]
    # Everything else is the text-to-image graph, the empty latent at the output size included.
    assert {k: v for k, v in two.items() if k in plain and k != "6"} == {
        k: v for k, v in plain.items() if k != "6"
    }
    for count, graph in enumerate(KLEIN_COMFY_EDIT, 1):
        assert graph.template_sha256 == edit_template_sha256(V4, count)
    with pytest.raises(KleinComfyProfileError):
        edit_graph_for(KLEIN_COMFY_PROFILE_V3, 1)
    with pytest.raises(KleinComfyProfileError):
        build_edit_graph(V4, **values, images=("a", "b", "c"))


# -- the item ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("request_value", [True, {"mode": "single_reference_edit"}])
def test_an_edit_that_does_not_ask_stays_on_forge_unchanged(
    tmp_path: Path, request_value: Any
) -> None:
    source = picture(tmp_path / "a.png")
    frozen, config = prepare_klein_edit_item(
        item(source, request_value), ["img2img"], backend_id="forge_webui"
    )
    assert json.dumps(config) == json.dumps(klein_edit_config(width=768, height=1024))
    assert frozen.metadata[KLEIN_EDIT_METADATA_KEY] == {
        "model_profile": config["backend_options"]["image"]["model_profile"],
        "mode": "single_reference_edit",
        "source_image_name": "a.png",
        "source_image_sha256": sha(source),
        "source_width": 768,
        "source_height": 1024,
    }


def test_forge_refuses_a_second_reference_and_an_unknown_engine(tmp_path: Path) -> None:
    source = picture(tmp_path / "a.png")
    with pytest.raises(KleinProfileError, match="needs ComfyUI"):
        prepare_klein_edit_item(item(source, {"second_reference": str(source)}), ["img2img"])
    with pytest.raises(KleinProfileError, match="not on 'other'"):
        prepare_klein_edit_item(item(source, {"engine": "other"}), ["img2img"])


def test_preparing_a_frozen_comfyui_item_again_keeps_its_engine_and_references(
    tmp_path: Path,
) -> None:
    source, second = picture(tmp_path / "a.png"), picture(tmp_path / "b.png", (1024, 1024))
    frozen, config = prepare_klein_edit_item(item(source, comfy(second)), ["img2img"])
    assert prepare_klein_edit_item(frozen, ["img2img"]) == (frozen, config)


@pytest.mark.parametrize(
    ("size", "second_size", "match"),
    [
        ((500, 500), None, "picture to edit does not fit .*size 500x500"),
        ((768, 1024), (645, 480), "second reference picture does not fit .*size 645x480"),
    ],
)
def test_a_wrong_size_is_refused_before_anything_is_queued(
    tmp_path: Path, size: Any, second_size: Any, match: str
) -> None:
    source = picture(tmp_path / "a.png", size)
    second = picture(tmp_path / "b.png", second_size) if second_size else None
    with pytest.raises(KleinComfyProfileError, match=match):
        build(tmp_path, item(source, comfy(second)))


def test_a_photo_stored_sideways_is_judged_by_its_upright_size(tmp_path: Path) -> None:
    source = tmp_path / "a.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new("RGB", (760, 1000)).save(source, exif=exif)
    with pytest.raises(KleinComfyProfileError, match="size 1000x760"):
        build(tmp_path, item(source, comfy()))


def test_a_lora_an_empty_prompt_or_a_missing_file_is_refused(tmp_path: Path) -> None:
    source = picture(tmp_path / "a.png")
    with pytest.raises(KleinComfyProfileError, match="no LoRA with an edit"):
        build(tmp_path, item(source, comfy(), "Blue coat <lora:x:1>"))
    with pytest.raises(KleinProfileError, match="Describe the edit"):
        build(tmp_path, item(source, comfy(), " "))
    with pytest.raises(KleinComfyProfileError, match="second reference picture was not found"):
        build(tmp_path, item(source, comfy(tmp_path / "gone.png")))


# -- admission --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("two", [False, True])
def test_the_built_job_passes_every_queue_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, two: bool
) -> None:
    source = picture(tmp_path / "a.png")
    second = picture(tmp_path / "b.png", (1024, 1024)) if two else None
    (njr,) = build(tmp_path, item(source, comfy(second)))

    assert njr.backend_options["image"]["backend_id"] == "comfyui"
    assert (
        dict(njr.backend_options["image"]["model_profile"]) == KLEIN_COMFY_EDIT_PROFILE.reference()
    )
    assert list(njr.input_image_paths) == [
        str(source)
    ]  # one output: the second is not an input picture
    require_njr_operation(njr)
    validate_profile_njr(njr)
    install_klein_files(monkeypatch, tmp_path / "comfy")
    require_image_admission(njr)


def test_each_edit_is_its_own_job(tmp_path: Path) -> None:
    first, other = picture(tmp_path / "a.png"), picture(tmp_path / "b.png")
    jobs = build(tmp_path, item(first, comfy()), item(other, comfy()))
    assert [list(job.input_image_paths) for job in jobs] == [[str(first)], [str(other)]]


def test_no_other_rework_moves_to_comfyui() -> None:
    v4 = {"image": {"backend_id": "comfyui", "model_profile": V4.reference()}}
    v3 = {"image": {"backend_id": "comfyui", "model_profile": KLEIN_COMFY_PROFILE_V3.reference()}}
    plain = {"image": {"backend_id": "comfyui"}}
    assert runs_klein_edit(v4, ["img2img"])
    assert not runs_klein_edit(v4, ["img2img", "adetailer"])
    assert not runs_klein_edit(v4, ["upscale"])
    assert not runs_klein_edit(v3, ["img2img"])
    assert not runs_klein_edit(plain, ["img2img"])
    assert not runs_klein_edit({"image": {"model_profile": V4.reference()}}, ["img2img"])
    choice = followup_engine(plain, "sdxl.safetensors", ["img2img"], named=False)
    assert choice is not None and choice.engine != "comfyui"
    assert followup_engine(v4, V4.model_name, ["img2img"], named=True) is None
    with pytest.raises(OperationNotSupportedError):
        followup_engine(v3, V4.model_name, ["img2img"], named=False)


def test_a_plain_rework_of_a_version_4_picture_is_refused(tmp_path: Path) -> None:
    source = picture(tmp_path / "a.png")
    plain = ReprocessSourceItem(
        input_image_path=str(source),
        prompt="p",
        model=V4.model_name,
        config={
            "backend_options": {"image": {"backend_id": "comfyui", "model_profile": V4.reference()}}
        },
    )
    (njr,) = build(tmp_path, plain)
    with pytest.raises(OperationNotSupportedError, match="explicitly requested"):
        require_njr_operation(njr)
    with pytest.raises(KleinComfyProfileError):
        validate_profile_njr(njr)


def test_a_second_reference_is_refused_by_a_policy_without_it() -> None:
    ask = OperationRequest(
        stages=("img2img",), backend_id="comfyui", input_image_count=1, two_reference_edit=True
    )
    assert assess_operation(policy_for_profile(V4), ask).ready
    from src.image_backends.forge_klein_profile import KLEIN_PROFILE_V2

    forge = OperationRequest(
        stages=("img2img",), backend_id="forge_webui", input_image_count=1, two_reference_edit=True
    )
    assert (
        "second reference"
        in assess_operation(policy_for_profile(KLEIN_PROFILE_V2), forge).explain()
    )


def test_profile_intent_takes_text_to_image_and_an_edit_on_version_4_only() -> None:
    intent: dict[str, Any] = {
        "backend_id": "comfyui",
        "model_name": V4.model_name,
        "steps": 4,
        "width": 768,
        "height": 1024,
    }
    assert validate_profile_intent(V4, stage_names=["txt2img"], **intent) == "txt2img"
    assert validate_profile_intent(V4, stage_names=["img2img"], **intent) == "single_reference_edit"
    with pytest.raises(KleinComfyProfileError):
        validate_profile_intent(KLEIN_COMFY_PROFILE_V3, stage_names=["img2img"], **intent)


# -- the run ----------------------------------------------------------------------------------------------------------


def test_one_reference_is_uploaded_edited_and_named_in_the_receipt(tmp_path: Path) -> None:
    source = picture(tmp_path / "a.png")
    (njr,) = build(tmp_path, item(source, comfy()))
    client = EditClient(image_size=(768, 1024))
    result = run(tmp_path, njr, client)

    (payload,) = client.payloads
    graph = payload["prompt"]
    assert client.uploads[graph["20"]["inputs"]["image"]] == source.read_bytes()
    assert (graph["11"]["inputs"]["width"], graph["11"]["inputs"]["height"]) == (768, 1024)
    assert "23" not in graph
    manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
    assert manifest["stage"] == "img2img"
    assert manifest["input_image"] == str(source)
    assert manifest["artifact"]["stage"] == "img2img"
    assert manifest["comfy_klein"]["mode"] == "single_reference_edit"
    assert [r["sha256"] for r in manifest["comfy_klein"]["references"]] == [sha(source)]
    assert manifest["comfy_klein"]["graph"]["id"] == "flux2_klein_4b_edit_1_reference"


def test_two_references_with_the_same_file_name_keep_their_order(tmp_path: Path) -> None:
    source = picture(tmp_path / "one" / "same.png", color="red")
    second = picture(tmp_path / "two" / "same.png", (1024, 1024), "blue")
    for first, other, size in (
        (source, second, (768, 1024)),
        (second, source, (1024, 1024)),
    ):
        (njr,) = build(tmp_path, item(first, comfy(other)))
        client = EditClient(image_size=size)
        result = run(tmp_path, njr, client)
        graph = client.payloads[0]["prompt"]
        assert client.uploads[graph["20"]["inputs"]["image"]] == first.read_bytes()
        assert client.uploads[graph["23"]["inputs"]["image"]] == other.read_bytes()
        assert (graph["11"]["inputs"]["width"], graph["11"]["inputs"]["height"]) == size
        manifest = json.loads(Path(result["manifest_path"]).read_text(encoding="utf-8"))
        assert manifest["comfy_klein"]["mode"] == MODE_TWO_REFERENCE_EDIT
        assert [r["sha256"] for r in manifest["comfy_klein"]["references"]] == [
            sha(first),
            sha(other),
        ]
    assert not list((tmp_path / "jobs").iterdir())  # the upload copies are gone


@pytest.mark.parametrize("changed", ["a.png", "b.png"])
def test_a_file_changed_since_the_item_was_made_is_refused(tmp_path: Path, changed: str) -> None:
    source, second = picture(tmp_path / "a.png"), picture(tmp_path / "b.png")
    (njr,) = build(tmp_path, item(source, comfy(second)))
    picture(tmp_path / changed, color="green")
    client = EditClient(image_size=(768, 1024))
    with pytest.raises(KleinComfyProfileError, match=f"{changed}.*changed after the job was made"):
        run(tmp_path, njr, client)
    (tmp_path / changed).unlink()
    with pytest.raises(KleinComfyProfileError, match="is missing"):
        run(tmp_path, njr, client)
    assert not client.payloads and not client.uploads


def test_a_missing_reference_node_is_named_and_nothing_is_queued(tmp_path: Path) -> None:
    (njr,) = build(tmp_path, item(picture(tmp_path / "a.png"), comfy()))
    client = EditClient(image_size=(768, 1024))
    del client.info["ReferenceLatent"]
    with pytest.raises(Exception, match="no 'ReferenceLatent' node"):
        run(tmp_path, njr, client)
    assert not client.payloads and not client.uploads


def test_a_stage_whose_first_reference_is_not_the_input_picture_is_refused(tmp_path: Path) -> None:
    source, second = picture(tmp_path / "a.png"), picture(tmp_path / "b.png")
    (njr,) = build(tmp_path, item(source, comfy(second)))
    stage = PipelineRunner._stage_config_for_njr(njr, "img2img")
    stage["extra"][KLEIN_REFERENCES_KEY].reverse()
    from src.image_backends.comfy_klein_edit import klein_edit_references

    with pytest.raises(KleinComfyProfileError, match="first reference picture"):
        klein_edit_references(V4, stage, input_paths=[source], prompt="p")
