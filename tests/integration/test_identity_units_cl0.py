"""CL-0: identity units through PromptPack -> NJR -> queue -> Forge (fakes only).

``PromptPack row -> compiler (identity reference folder) -> immutable NJR -> JobService -> SQLite -> PipelineRunner ->
ForgeWebUIImageBackend -> pre-dispatch file verification -> executor -> ForgeWebUIClient``, with only
``requests.Session.request`` replaced. This proves the contract, the refusals and the wire; it does **not** prove that a real
Forge applies an identity (that is a separately authorized GPU check).
"""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest

from src.api.forge_client import ForgeWebUIClient
from src.conditioning.controlnet import CONTRACT, UNIT_CONTRACT, FrozenControlNet
from src.conditioning.openpose import OpenPoseDeclarationError, new_declaration
from src.conditioning.openpose_snapshot import verify_frozen
from src.image_backends import forge_identity_files
from src.image_backends import forge_klein_assets as klein_assets
from src.pipeline.njr_core_v26 import thaw_json
from src.pipeline.openpose_compile import OpenPoseCompileError, OpenPoseCompiler
from src.queue.job_model import JobStatus
from tests.conditioning.openpose_fixtures_210 import png_bytes, write_controlnet_weights
from tests.conditioning.test_identity_units_cl0 import (
    IID_ADAPTER,
    IID_CONTROLNET,
    PLUS_FACE,
    instantid,
    plus_face,
)
from tests.helpers.fake_webui_transport import FakeWebUITransport
from tests.helpers.njr_queue_harness import run_njr_via_queue
from tests.image_backends.test_forge_identity_cl0 import MODULES, Install
from tests.pipeline.test_openpose_compile_210 import CN_MODEL, SDXL, Harness, _slot

POSE = {
    **new_declaration("Standing/relaxed.png", model=CN_MODEL),
    "contract": UNIT_CONTRACT,
    "modality": "openpose",
}
REFERENCE = png_bytes(200, 260, (120, 60, 30))


@pytest.fixture(autouse=True)
def _forge_configured(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "src.image_backends.image_backend_types.configured_image_backend_id", lambda: "forge_webui"
    )


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    harness = Harness(tmp_path)
    monkeypatch.setenv("STABLENEW_WEBUI_ROOT", str(tmp_path / "webui"))
    write_controlnet_weights(
        tmp_path / "webui" / "models" / "ControlNet" / f"{CN_MODEL}.safetensors", "sdxl"
    )
    install = Install(tmp_path, monkeypatch)
    install.write_all()
    references = tmp_path / "identity_references"
    (references / "cast").mkdir(parents=True)
    (references / "cast" / "me.png").write_bytes(REFERENCE)
    harness.compiler = OpenPoseCompiler(
        webui_root=tmp_path / "webui",
        snapshot_root=tmp_path / "snapshots",
        header_probe=lambda _name: None,
        identity_root=references,
    )
    monkeypatch.setattr(
        klein_assets, "resolve_owned_forge_data_dir", lambda *_a, **_k: install.data
    )
    return harness, install, references


def _client(transport: FakeWebUITransport) -> ForgeWebUIClient:
    client = ForgeWebUIClient(base_url="http://127.0.0.1:7861", options_write_enabled=True)
    client._session.request = transport  # type: ignore[method-assign]
    client._options_min_interval_seconds = 0.0
    return client


def _transport(**options) -> FakeWebUITransport:
    return FakeWebUITransport(
        flavor="forge",
        checkpoint=SDXL,
        controlnet_models=options.pop(
            "models", [PLUS_FACE, IID_ADAPTER, IID_CONTROLNET, f"{CN_MODEL} [a1b2c3d4]"]
        ),
        controlnet_modules=options.pop("modules", MODULES),
        **options,
    )


def _run(njr, transport, tmp_path: Path, name: str = "run"):
    return run_njr_via_queue(
        njr, _client(transport), timeout_seconds=60.0, artifact_root=tmp_path / name
    )


def _declaration(*units: dict) -> dict:
    return {"contract": CONTRACT, "units": list(units)}


def _build(harness, *units: dict):
    return harness.build(
        [_slot(0, "a portrait of a woman", controlnet_units=_declaration(*units))]
    )[0]


def _identity(asset: str = "cast/me.png", **extra) -> dict:
    return plus_face(asset=asset, **extra)


def test_a_reference_and_a_pose_reach_forge_as_two_units_in_order(world, tmp_path) -> None:
    harness, _install, _references = world
    njr = _build(harness, _identity(weight=0.7), POSE)
    frozen = FrozenControlNet.from_config(njr.config["controlnet_units"])
    original = thaw_json(njr.config["controlnet_units"])
    assert [(u.modality, u.module) for u in frozen.units] == [
        ("identity", "CLIP-ViT-H (IPAdapter)"),
        ("openpose", "None"),
    ]
    assert (
        frozen.units[0].image.asset == "cast/me.png"
        and Path(frozen.units[0].image.snapshot_path).parent.name != "openpose"
    )

    transport = _transport()
    entry = _run(njr, transport, tmp_path)

    assert entry.status is JobStatus.COMPLETED, entry.error_message
    args = transport.payloads["/sdapi/v1/txt2img"][0]["alwayson_scripts"]["ControlNet"]["args"]
    assert [(a["module"], a["model"]) for a in args] == [
        ("CLIP-ViT-H (IPAdapter)", PLUS_FACE),
        ("None", f"{CN_MODEL} [a1b2c3d4]"),
    ]
    assert base64.b64decode(args[0]["image"]) == REFERENCE and args[0]["weight"] == 0.7
    assert base64.b64decode(args[1]["image"]) == harness.library_files["Standing/relaxed.png"]
    assert thaw_json(njr.config["controlnet_units"]) == original
    result = json.dumps(entry.result, default=str)
    assert base64.b64encode(REFERENCE).decode()[:64] not in result
    variant = entry.result["variants"][0]
    assert [
        u["modality"] for u in variant["image_backend_metadata"]["controlnet_conditioning"]["units"]
    ] == ["identity", "openpose"]
    assert [
        u["preprocessor"]
        for u in variant["image_backend_metadata"]["controlnet_conditioning"]["units"]
    ] == [
        "CLIP-ViT-H (IPAdapter)",
        "None",
    ]
    for artifact in (tmp_path / "run").rglob("*.json"):
        assert base64.b64encode(REFERENCE).decode()[:64] not in artifact.read_text(
            encoding="utf-8", errors="ignore"
        )


def test_instantid_with_a_pose_is_three_units(world, tmp_path) -> None:
    harness, _install, _references = world
    adapter, keypoints = (dict(u, asset="cast/me.png") for u in instantid())
    njr = _build(harness, adapter, keypoints, POSE)

    transport = _transport()
    entry = _run(njr, transport, tmp_path)

    assert entry.status is JobStatus.COMPLETED, entry.error_message
    args = transport.payloads["/sdapi/v1/txt2img"][0]["alwayson_scripts"]["ControlNet"]["args"]
    assert [a["module"] for a in args] == [
        "InsightFace (InstantID)",
        "instant_id_face_keypoints",
        "None",
    ]
    assert args[1]["processor_res"] == 1024


def test_the_reference_is_frozen_so_replacing_the_file_afterwards_changes_nothing(
    world, tmp_path
) -> None:
    harness, _install, references = world
    njr = _build(harness, _identity())
    (references / "cast" / "me.png").write_bytes(png_bytes(120, 120, (1, 2, 3)))
    transport = _transport()
    assert _run(njr, transport, tmp_path).status is JobStatus.COMPLETED
    args = transport.payloads["/sdapi/v1/txt2img"][0]["alwayson_scripts"]["ControlNet"]["args"]
    assert base64.b64decode(args[0]["image"]) == REFERENCE


def test_a_missing_reference_refuses_the_build_naming_the_reference_folder(world) -> None:
    harness, _install, _references = world
    with pytest.raises(OpenPoseCompileError, match="Identity reference picture 'cast/gone.png'"):
        _build(harness, _identity(asset="cast/gone.png"))


@pytest.mark.parametrize("asset", ["../outside.png", "C:/x.png", "cast/me.txt", "/abs/me.png"])
def test_an_escaping_or_non_image_reference_is_refused_by_the_declaration(world, asset) -> None:
    harness, _install, _references = world
    with pytest.raises((OpenPoseCompileError, OpenPoseDeclarationError)):
        _build(harness, {**_identity(), "asset": asset})


def test_a_reference_is_never_read_from_the_openpose_library(world) -> None:
    harness, _install, _references = world
    with pytest.raises(OpenPoseCompileError, match="Identity reference picture"):
        _build(
            harness, _identity(asset="Standing/relaxed.png")
        )  # exists only as an OpenPose library picture


@pytest.mark.parametrize(
    "root, relative",
    [
        ("controlnet", "ip-adapter-plus-face_sdxl_vit-h.safetensors"),
        ("forge_preprocessor", "CLIP-ViT-H-14.safetensors"),
    ],
)
def test_a_missing_identity_file_refuses_the_job_before_any_generation_request(
    world, tmp_path, root, relative
) -> None:
    harness, install, _references = world
    njr = _build(harness, _identity(), POSE)
    install.path(root, relative).unlink()

    transport = _transport()
    entry = _run(njr, transport, tmp_path)

    assert entry.status is JobStatus.FAILED
    assert "does not let Forge download" in (entry.error_message or "") and relative in (
        entry.error_message or ""
    )
    assert transport.generation_calls == []  # nothing was dispatched, and nothing was fetched


def test_forge_not_advertising_the_identity_preprocessor_refuses_the_job(world, tmp_path) -> None:
    harness, _install, _references = world
    njr = _build(harness, _identity())
    transport = _transport(modules=["None"])
    entry = _run(njr, transport, tmp_path)
    assert entry.status is JobStatus.FAILED and "identity preprocessor" in (
        entry.error_message or ""
    )
    assert transport.generation_calls == []


def test_the_verification_cache_is_the_only_state_between_runs(world, tmp_path) -> None:
    harness, install, _references = world
    njr = _build(harness, _identity())
    assert _run(njr, _transport(), tmp_path, "one").status is JobStatus.COMPLETED
    install.path("forge_preprocessor", "CLIP-ViT-H-14.safetensors").write_bytes(
        b"tampered after the first run"
    )
    entry = _run(njr, _transport(), tmp_path, "two")
    assert entry.status is JobStatus.FAILED and "CLIP-ViT-H-14" in (entry.error_message or "")
    forge_identity_files.clear_verified_cache()
    _ = verify_frozen


def test_the_pc_editors_instantid_choice_compiles_to_exactly_both_units(world, tk_root) -> None:
    """INSTANTID-USE: what the PC units editor saves goes through the real compile unchanged."""

    from src.conditioning import identity_unit as face
    from src.gui.widgets.controlnet_units_panel import ControlNetUnitsPanel

    harness, _install, _references = world
    panel = ControlNetUnitsPanel(tk_root, runner=lambda work, done: done(work(), None), lazy=True)
    try:
        panel.add_unit("identity")
        panel._on_map_picked("cast/me.png")
        panel.variables["model"].set(face.INSTANTID_MODEL)
        panel._edit()
        declaration = panel.get_declaration()
    finally:
        panel.destroy()
    njr = _build(harness, *declaration["units"])
    frozen = FrozenControlNet.from_config(njr.config["controlnet_units"])
    assert [(u.modality, u.image.asset) for u in frozen.units] == [
        ("identity", "cast/me.png"),
        ("identity_keypoints", "cast/me.png"),
    ]
    assert [
        (u["model"], u["weight"], u["guidance_start"], u["guidance_end"])
        for u in declaration["units"]
    ] == [(IID_ADAPTER, 0.6, 0.0, 1.0), (IID_CONTROLNET, 0.7, 0.0, 0.6)]
    compiled = thaw_json(njr.config["controlnet_units"])["units"]
    for made, sent in zip(declaration["units"], compiled, strict=True):
        text = json.dumps(sent)
        assert f'"weight": {made["weight"]}' in text
        assert f'"guidance_end": {made["guidance_end"]}' in text
