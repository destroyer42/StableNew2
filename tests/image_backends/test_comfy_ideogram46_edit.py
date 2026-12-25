"""IMG-IDEOGRAM46-EDIT: one picture changed by Ideogram 4.6 on ComfyUI (no ComfyUI, GPU or model)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

from src.controller.review_batch_service import prepare_review_batch
from src.image_backends.comfy_ideogram46_edit import (
    EDIT_MAX_PIXELS,
    IDEOGRAM46_EDIT_METADATA_KEY,
    IDEOGRAM46_SOURCE_KEY,
    runs_ideogram46_edit,
)
from src.image_backends.comfy_ideogram46_graphs import (
    EDIT_NODE_CLASSES,
    IDEOGRAM46_EDIT,
    IDEOGRAM46_EDIT_MAGIC,
    IDEOGRAM46_MAGIC,
    IDEOGRAM46_T2I_LORA,
    SAVE_NODE_ID,
    SNAPBACK_NODE_CLASS,
    _edit_template,
    build_edit_graph,
    build_magic_graph,
    build_t2i_graph,
    graph_for_ideogram46_profile,
)
from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_EDIT_PROFILE as V3,
)
from src.image_backends.comfy_ideogram46_profile import (
    IDEOGRAM46_PROFILE_V2 as V2,
)
from src.image_backends.comfy_ideogram46_profile import (
    LATEST_IDEOGRAM46_PROFILE,
    Ideogram46ProfileError,
    ideogram46_profile_for_model,
    ideogram46_profile_for_reference,
)
from src.image_backends.exact_model_profile import validate_profile_njr
from src.image_backends.forge_klein_profile import KLEIN_EDIT_METADATA_KEY
from src.image_backends.model_policy import policy_for_profile
from src.image_backends.operation_compatibility import require_njr_operation
from src.pipeline.image_admission import require_image_admission
from src.pipeline.pipeline_runner import PipelineRunner
from src.pipeline.reprocess_builder import ReprocessJobBuilder, ReprocessSourceItem
from tests.helpers.comfy_image_fakes import Pipeline, Token, system_stats
from tests.image_backends.test_comfy_ideogram46_profile import (
    TwoStepClient,
    make_backend,
    object_info,
    request,
)

pytestmark = pytest.mark.usefixtures("isolated_cwd")

INSTRUCTION = "make the bicycle red"
WRITTEN = '{"instruction_caption": {"edit": "the bicycle is red"}}'


def picture(path: Path, size: tuple[int, int] = (832, 1216), color: str = "red") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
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
        metadata={IDEOGRAM46_EDIT_METADATA_KEY: True, **metadata},
    )


def build(tmp_path: Path, *items: ReprocessSourceItem, stages: tuple[str, ...] = ("img2img",)):
    plan = ReprocessJobBuilder().build_grouped_reprocess_jobs(
        items=list(items), stages=list(stages), output_dir=str(tmp_path / "out"), batch_size=4
    )
    return plan.jobs


class EditClient(TwoStepClient):
    """Answers the writer and the edit, and stores uploads by name as ComfyUI does."""

    def __init__(self, *, snapback: bool, size: tuple[int, int]) -> None:
        info = object_info()
        names = (*EDIT_NODE_CLASSES, *([SNAPBACK_NODE_CLASS] if snapback else []))
        for name in names:
            info.setdefault(name, {"input": {"required": {}}})
        super().__init__(caption=WRITTEN, size=size, info=info, stats=system_stats())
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
    result = PipelineRunner._execute_image_backend(
        runner,  # type: ignore[arg-type]
        backend_id="comfyui",
        stage_name="img2img",
        njr=njr,
        stage_config=PipelineRunner._stage_config_for_njr(njr, "img2img"),
        run_dir=tmp_path / "run",
        input_image_path=Path(njr.input_image_paths[0]),
        image_name="img2img_p01",
        prompt=njr.positive_prompt,
        negative_prompt=njr.negative_prompt,
        cancel_token=Token(),
        selected_model=PipelineRunner._selected_stage_model("img2img", {}, njr=njr),
        selected_vae=None,
    )
    assert result is not None
    return result


# -- profile and graph ---------------------------------------------------------------------------------------------


def test_the_edit_is_its_own_version_and_never_what_a_model_name_gets() -> None:
    latest = LATEST_IDEOGRAM46_PROFILE
    assert not latest.edits and ideogram46_profile_for_model(V2.model_name) is latest
    assert ideogram46_profile_for_reference(V3.reference()) is V3
    assert V3.version == 3 and V3.edits and not V2.edits and V3.max_loras == 0
    policy = policy_for_profile(V3)
    assert policy.stages == ("img2img",) and policy.modes == ("single_reference_edit",)


def test_the_edit_graph_is_the_trials() -> None:
    graph = build_edit_graph(
        V3, caption=WRITTEN, image="a.png", seed=9, filename_prefix="p", snapback=True
    )
    kind = {name: node["class_type"] for name, node in graph.items()}
    assert set(kind.values()) == {*EDIT_NODE_CLASSES, SNAPBACK_NODE_CLASS}
    [load] = [n for n in kind if kind[n] == "LoadImage"]
    [resize] = [n for n in kind if kind[n] == "ResizeImageMaskNode"]
    [reference] = [n for n in kind if kind[n] == "ReferenceMultiLatent"]
    [size] = [n for n in kind if kind[n] == "GetImageSize"]
    assert graph[load]["inputs"] == {"image": "a.png"}
    assert graph[resize]["inputs"] == {
        "input": [load, 0],
        "resize_type": "stretch to multiple",
        "resize_type.multiple": 32,
        "scale_method": "lanczos",
    }
    assert graph[reference]["inputs"] == {
        "positive": ["5", 0],
        "vae": ["3", 0],
        "resolution": "keep resolution",
        "images.image0": [resize, 0],
    }
    assert graph[size]["inputs"] == {"image": [resize, 0]}
    assert graph["10"]["inputs"] == {
        "steps": 12, "width": [size, 0], "height": [size, 1], "mu": 1.25, "std": 2.25, "alpha": 0.25
    }  # fmt: skip
    assert graph["6"]["inputs"]["conditioning"] == [reference, 0]
    assert graph["12"]["inputs"]["latent_image"] == [reference, 2]
    assert graph["7"]["inputs"] == {"sampler_name": "euler"}
    [snap] = [n for n in kind if kind[n] == SNAPBACK_NODE_CLASS]
    assert graph[snap]["inputs"] == {
        "image": ["13", 0], "reference": [load, 0], "change_threshold": 15.0, "blur": 8.0,
        "feather": 60.0, "shade_match": True,
    }  # fmt: skip
    assert graph[SAVE_NODE_ID]["inputs"]["images"] == [snap, 0]

    plain = build_edit_graph(
        V3, caption=WRITTEN, image="a.png", seed=9, filename_prefix="p", snapback=False
    )
    assert SNAPBACK_NODE_CLASS not in {node["class_type"] for node in plain.values()}
    assert plain[SAVE_NODE_ID]["inputs"]["images"] == ["13", 0]
    with pytest.raises(Ideogram46ProfileError, match="has no edit graph"):
        build_edit_graph(V2, caption="", image="a", seed=0, filename_prefix="p", snapback=False)


def test_the_edit_graph_hashes_are_pinned() -> None:
    assert graph_for_ideogram46_profile(V3) is IDEOGRAM46_EDIT
    assert (
        IDEOGRAM46_EDIT.template_sha256
        == "6aff4a9327fb5b2ad83375323e4f0f127bde7ea84e88bc5c530bfdd70dc6c416"
    )
    assert (
        IDEOGRAM46_EDIT_MAGIC.template_sha256
        == "4d570dd2c424b3a85cbda4c949ac483b75cbcf8c825eb530f3bd76c5802c7df2"
    )
    assert _edit_template(V3) == {
        "edit": IDEOGRAM46_EDIT.template_sha256,
        "magic": IDEOGRAM46_EDIT_MAGIC.template_sha256,
    }


# -- the job -------------------------------------------------------------------------------------------------------


def test_one_picture_becomes_one_frozen_job(tmp_path: Path) -> None:
    source = picture(tmp_path / "source.png")
    [job] = build(tmp_path, item(source))

    assert job.positive_prompt == INSTRUCTION and job.negative_prompt == ""
    assert job.base_model == V3.model_name and list(job.input_image_paths) == [str(source)]
    assert list(job.stage_chain_labels) == ["img2img"]
    assert job.backend_options["image"]["backend_id"] == "comfyui"
    assert job.backend_options["image"]["model_profile"] == V3.reference()
    stage = PipelineRunner._stage_config_for_njr(job, "img2img")
    frozen = {**stage, **(stage.get("extra") or {})}[IDEOGRAM46_SOURCE_KEY]
    assert dict(frozen) == {
        "path": str(source),
        "sha256": sha(source),
        "width": 832,
        "height": 1216,
    }
    [recorded] = job.extra_metadata["reprocess"]["source_items"]
    assert dict(recorded["metadata"][IDEOGRAM46_EDIT_METADATA_KEY]) == {
        "model_profile": V3.reference(),
        "mode": "single_reference_edit",
        "source_image_name": "source.png",
        "source_image_sha256": sha(source),
        "source_width": 832,
        "source_height": 1216,
    }
    assert runs_ideogram46_edit(job.backend_options, ("img2img",))
    validate_profile_njr(job)
    require_njr_operation(job)
    require_image_admission(job)


def test_two_marked_pictures_are_two_jobs(tmp_path: Path) -> None:
    pictures = [picture(tmp_path / f"{color}.png", color=color) for color in ("red", "blue")]
    jobs = build(tmp_path, *(item(p) for p in pictures))
    assert [list(job.input_image_paths) for job in jobs] == [[str(p)] for p in pictures]


@pytest.mark.parametrize("size", [(4000, 3000), (1536, 1024), (1600, 640), (200, 900)])
def test_a_picture_outside_the_sizes_is_refused_before_a_job_exists(tmp_path: Path, size) -> None:
    source = picture(tmp_path / "big.png", size)
    with pytest.raises(Ideogram46ProfileError) as refused:
        build(tmp_path, item(source))
    said = str(refused.value)
    assert f"{size[0]}x{size[1]}" in said and "megapixels" in said and "\n" not in said


def test_the_largest_edit_is_half_of_the_largest_picture_the_trial_made() -> None:
    assert EDIT_MAX_PIXELS == 1536 * 1536 // 2 and 1024 * 1024 <= EDIT_MAX_PIXELS


def test_a_missing_or_unreadable_picture_is_refused(tmp_path: Path) -> None:
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not a picture")
    with pytest.raises(Ideogram46ProfileError, match="cannot be read: broken.png$"):
        build(tmp_path, item(broken))
    with pytest.raises(Ideogram46ProfileError, match="was not found: gone.png$"):
        build(tmp_path, item(tmp_path / "gone.png"))


def test_a_picture_changed_or_gone_after_preview_is_refused_at_the_queue(tmp_path: Path) -> None:
    source = picture(tmp_path / "source.png")
    [job] = build(tmp_path, item(source))
    picture(source, color="blue")
    with pytest.raises(Ideogram46ProfileError, match="changed after the edit was made"):
        require_image_admission(job)
    source.unlink()
    with pytest.raises(Ideogram46ProfileError, match="is missing: source.png"):
        require_image_admission(job)


@pytest.mark.parametrize(
    ("changes", "stages", "message"),
    [
        ({"prompt": "  "}, ("img2img",), "Describe the edit"),
        ({"prompt": "<lora:x:1> red"}, ("img2img",), "takes no LoRA"),
        ({KLEIN_EDIT_METADATA_KEY: True}, ("img2img",), "not both"),
        ({}, ("img2img", "upscale"), "img2img only"),
    ],
)
def test_what_an_edit_does_not_take_is_refused(tmp_path: Path, changes, stages, message) -> None:
    with pytest.raises(Ideogram46ProfileError, match=message):
        build(tmp_path, item(picture(tmp_path / "s.png"), **changes), stages=stages)


def test_the_review_batch_shows_the_plain_reason(tmp_path: Path) -> None:
    def prepare(source: Path):
        return prepare_review_batch(
            SimpleNamespace(extract_reprocess_baseline=lambda _path: {"model": "sdxl"}),
            image_paths=[str(source)],
            stages=["img2img"],
            fallback_config={},
            prompt_delta=INSTRUCTION,
            prompt_mode="replace",
            source_metadata_by_image={str(source): {IDEOGRAM46_EDIT_METADATA_KEY: True}},
        )

    fine = prepare(picture(tmp_path / "fine.png"))
    assert not fine.blocked and len(fine.jobs) == 1
    assert fine.jobs[0].positive_prompt == INSTRUCTION
    [blocked] = prepare(picture(tmp_path / "big.png", (3000, 3000))).blocked
    assert blocked.error.startswith("The picture to edit is 3000x3000;")


# -- the run -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("snapback", "expected"), [(True, (840, 1220)), (False, (832, 1216))])
def test_a_run_uploads_writes_and_edits_and_says_whether_snapback_ran(
    tmp_path: Path, snapback: bool, expected: tuple[int, int]
) -> None:
    source = picture(tmp_path / "source.png", (840, 1220))
    [job] = build(tmp_path, item(source))
    client = EditClient(snapback=snapback, size=expected)
    result = run(tmp_path, job, client)

    writer, edit = [payload["prompt"] for payload in client.payloads]
    [name] = client.uploads
    assert client.uploads[name] == source.read_bytes()
    assert writer["7"]["inputs"]["prompt"] == INSTRUCTION
    assert writer["7"]["inputs"]["images.image1"] == ["14", 0]
    assert writer["14"]["inputs"]["image"] == edit["14"]["inputs"]["image"] == name
    assert edit["5"]["inputs"]["text"] == WRITTEN
    kinds = {node["class_type"] for node in edit.values()}
    assert (SNAPBACK_NODE_CLASS in kinds) is snapback

    manifest = json.loads(json.dumps(result, default=str))
    text = json.dumps(manifest)
    assert manifest["stage"] == "img2img" and manifest["input_image"] == str(source)
    assert f'"snapback": {str(snapback).lower()}' in text and sha(source) in text
    with Image.open(result["path"]) as made:
        assert made.size == expected


def test_a_source_changed_while_it_waited_sends_nothing(tmp_path: Path) -> None:
    source = picture(tmp_path / "source.png")
    [job] = build(tmp_path, item(source))
    picture(source, color="blue")
    client = EditClient(snapback=True, size=(832, 1216))
    with pytest.raises(Exception, match="changed after the edit was made"):
        run(tmp_path, job, client)
    assert client.payloads == [] and client.uploads == {}


# -- text-to-image is as it was ------------------------------------------------------------------------------------


def test_a_plain_picture_has_the_same_graphs_and_record_as_before(tmp_path: Path) -> None:
    client = TwoStepClient(info=object_info(), stats=system_stats())
    backend, _ = make_backend(tmp_path, client)
    options = {"image": {"backend_id": "comfyui", "model_profile": V2.reference()}}
    result = backend.execute(Pipeline(), request(tmp_path, backend_options=options))

    writer, picture_graph = [payload["prompt"] for payload in client.payloads]
    assert writer == build_magic_graph(
        V2, prompt=request(tmp_path).prompt, width=1024, height=1024, seed=77
    )
    prefix = picture_graph[SAVE_NODE_ID]["inputs"]["filename_prefix"]
    assert picture_graph == build_t2i_graph(
        V2,
        caption='{"high_level_description": "written by the prompt writer"}',
        width=1024,
        height=1024,
        seed=77,
        filename_prefix=prefix,
    )
    # The two frozen templates of the version before the edit.
    assert IDEOGRAM46_T2I_LORA.template_sha256 == graph_for_ideogram46_profile(V2).template_sha256
    assert IDEOGRAM46_MAGIC.template_sha256.startswith("3b6e91117a1da3ee")
    text = repr(result)
    assert "'stage': 'txt2img'" in text and "'version': 2" in text
    for new in ("snapback", "'input_image'", IDEOGRAM46_SOURCE_KEY, "single_reference_edit"):
        assert new not in text
