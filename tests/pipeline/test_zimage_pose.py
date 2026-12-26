"""ZIMAGE-POSE-LITE-ON: one Pose / Body Position unit guides a Z-Image picture on ComfyUI.

The real PromptPack compile, engine choice, admission and ComfyUI leg; only ComfyUI itself and the model files are fakes.
"""

from __future__ import annotations

import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from PIL import Image

import src.api.webui_runtime_identity as identity
from src.gui_v2.controlnet_guidance import describe_readiness, new_unit
from src.image_backends import comfy_zimage_graphs, comfy_zimage_pose
from src.image_backends.comfy_zimage_pose import POSE_MODEL
from src.image_backends.comfy_zimage_profile import ZIMAGE_COMFY_FP8_V2, ZImageComfyProfileError
from src.image_backends.forge_zimage_profile import ZIMAGE_PROFILE_V1
from src.image_backends.model_policy import resolve_model_policy
from src.image_backends.openpose_capability import assess_zimage_pose_target
from src.image_backends.operation_compatibility import OperationNotSupportedError
from src.pipeline.image_admission import require_image_admission
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.openpose_compile import OpenPoseCompileError
from src.prompting.pack_target_readiness import assess_pack_readiness
from tests.helpers.comfy_image_fakes import FakeComfyClient, Pipeline, system_stats
from tests.image_backends.test_comfy_klein_profile import make_backend, request
from tests.image_backends.test_comfy_zimage_profile import info
from tests.pipeline.test_openpose_compile_210 import Harness, _slot

P = ZIMAGE_COMFY_FP8_V2
FORGE_NAME = ZIMAGE_PROFILE_V1.transformer.filename
ASSET = "Standing/relaxed.png"


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    values = {"image_backend_default": "automatic"}
    monkeypatch.delenv("STABLENEW_WEBUI_RUNTIME_IDENTITY", raising=False)
    monkeypatch.setattr(identity, "load_backend_settings", lambda config_manager=None: values)
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id",
        lambda: "comfyui" if values["image_backend_default"] == "comfyui" else "forge_webui",
    )
    monkeypatch.setattr(comfy_zimage_graphs, "require_zimage_comfy_files", lambda profile: None)
    monkeypatch.setattr(comfy_zimage_pose, "require_pose_file", lambda: "pose")
    return values


def units(*changes: dict[str, Any]) -> dict[str, Any]:
    made = [{**new_unit("openpose", asset=ASSET), **change} for change in (changes or ({},))]
    return {"contract": "controlnet.v1", "units": made}


def build(tmp_path: Path, declared: dict[str, Any], **slot: Any) -> Any:
    return Harness(tmp_path).build(
        [_slot(0, "a person standing", controlnet_units=declared, **slot)], model=FORGE_NAME
    )[0]


def test_automatic_sends_a_pose_job_to_comfyui_with_the_pinned_guide(
    engine: dict, tmp_path: Path
) -> None:
    record = build(tmp_path, units())
    require_image_admission(record)

    assert record.base_model == P.model_name
    assert record.backend_options["image"]["backend_id"] == "comfyui"
    (unit,) = thaw_json(record.config)["controlnet_units"]["units"]
    assert (unit["model"], unit["weight"], unit["asset"]) == (POSE_MODEL.filename, 1.0, ASSET)


def test_a_missing_guide_file_is_said_and_nothing_falls_back_silently(
    engine: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def missing() -> str:
        raise ZImageComfyProfileError("the pose guide is missing")

    monkeypatch.setattr(comfy_zimage_pose, "require_pose_file", missing)
    engine["image_backend_default"] = "comfyui"
    with pytest.raises(OperationNotSupportedError, match="pose guide is missing"):
        build(tmp_path, units())


def test_a_fixed_forge_engine_refuses_the_pose_at_compile(engine: dict, tmp_path: Path) -> None:
    engine["image_backend_default"] = "webui"
    with pytest.raises(OpenPoseCompileError, match="Automatic or ComfyUI"):
        build(tmp_path, units())


def test_a_job_automatic_keeps_on_forge_is_refused_not_run_without_the_pose(
    engine: dict, tmp_path: Path
) -> None:
    pin = P.loras[0].logical_name
    with pytest.raises(Exception, match="(?i)controlnet"):
        require_image_admission(build(tmp_path, units(), loras=[[pin, 0.6]]))


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        (({"guidance_end": 0.8},), "guidance"),
        (({"control_mode": "My prompt is more important"},), "control mode"),
        (({}, {}), "exactly one"),
        (({"modality": "canny"},), "exactly one Pose"),
    ],
)
def test_what_the_pose_node_cannot_do_is_refused(
    engine: dict, tmp_path: Path, changes: tuple[dict[str, Any], ...], words: str
) -> None:
    with pytest.raises(OpenPoseCompileError, match=words):
        build(tmp_path, units(*changes))


def test_another_strength_and_a_named_sdxl_model_run_with_words(
    engine: dict, tmp_path: Path
) -> None:
    record = build(tmp_path, units({"weight": 0.65, "model": "xinsir_openpose_sdxl"}))
    target = thaw_json(record.provenance.metadata)["conditioning"]["controlnet_units"]["target"]
    titles = " ".join(item["title"] for item in target["policy_warnings"])
    assert "rated at strength 1" in titles and "'xinsir_openpose_sdxl' is not used" in titles
    assert thaw_json(record.config)["controlnet_units"]["units"][0]["weight"] == 0.65


def test_the_pc_editor_needs_no_model_for_z_image() -> None:
    target = assess_zimage_pose_target(resolve_model_policy(FORGE_NAME), "forge_webui")
    ready = describe_readiness(
        units(), target=target, resources_loaded=True, library_identities={ASSET}
    )
    assert "choose a ControlNet model" not in ready.text and "Cannot execute" not in ready.text


def test_the_graph_sent_patches_the_guider_with_the_uploaded_map(
    engine: dict, tmp_path: Path
) -> None:
    record = build(tmp_path, units({"resize_mode": "Resize and Fill"}))

    class Client(FakeComfyClient):
        maps: list[tuple[str, bytes]] = []

        def upload_image(self, path: Path, *, expected_sha256: str) -> dict[str, str]:
            self.maps.append((path.name, path.read_bytes()))
            return {"name": path.name, "subfolder": ""}

    nodes = info()
    nodes["LoadImage"] = {"input": {"required": {}}}
    nodes["ZImageFunControlnet"] = {"input": {"required": {}}}
    nodes["ModelPatchLoader"] = {"input": {"required": {"name": [[POSE_MODEL.filename]]}}}
    client = Client(info=nodes, stats=system_stats(), image_size=(1024, 1024))
    backend, _manager = make_backend(tmp_path, client)
    result = backend.execute(
        Pipeline(),
        request(
            tmp_path,
            stage_config={"model": P.model_name, "steps": P.steps},
            selected_model=P.model_name,
            steps=P.steps,
            backend_options={"image": {"backend_id": "comfyui", "model_profile": P.reference()}},
            execution_config=thaw_json(record.config),
        ),
    )

    (payload,) = client.payloads
    graph = payload["prompt"]
    ((name, data),) = client.maps
    assert graph["50"]["inputs"]["image"] == name
    assert Image.open(io.BytesIO(data)).size == (1024, 1024)
    assert graph["51"]["inputs"]["name"] == POSE_MODEL.filename
    assert graph["52"]["inputs"]["strength"] == 1.0
    assert graph["6"]["inputs"]["model"] == ["52", 0]
    assert result is not None
    assert result.backend_metadata["graph"]["id"].endswith("_pose")


@pytest.mark.parametrize(
    ("declared", "words"),
    [(units(), ""), (units({}, {}), "exactly one"), (units({"guidance_end": 0.5}), "guidance")],
)
def test_pack_readiness_judges_a_z_image_pose_by_the_same_rules(
    declared: dict[str, Any], words: str
) -> None:
    slot = SimpleNamespace(index=0, text="a person", controlnet_units=declared)
    readiness = assess_pack_readiness(
        SimpleNamespace(slots=[slot], matrix=None, preset_data={}),
        resolve_model_policy(FORGE_NAME),
        model_name=FORGE_NAME,
        backend_id="forge_webui",
        dirty=False,
    )
    found = " ".join(readiness.refusals)
    assert "ControlNet" not in found
    assert words in found if words else not found
