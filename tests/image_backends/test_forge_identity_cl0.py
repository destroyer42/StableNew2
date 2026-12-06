"""CL-0: admission, wire projection and the pre-dispatch refusal of missing or unpinned identity files (fake files only).

The real pins name multi-gigabyte files, so the table is swapped (in place, per test) for tiny fake files whose size and
SHA-256 are pinned the same way; the code under test is the production code.
"""

from __future__ import annotations

import base64
import dataclasses
import hashlib
from pathlib import Path

import pytest

from src.assets import controlnet_identity as ident
from src.assets.controlnet_identity import (
    IDENTITY_MODELS,
    ROOT_CONTROLNET_DIR,
    ROOT_FORGE_INSIGHTFACE,
    ROOT_FORGE_PREPROCESSOR,
    PinnedFile,
)
from src.conditioning.controlnet import CONTRACT, FrozenControlNet
from src.conditioning.openpose_snapshot import FrozenOpenPose
from src.image_backends import forge_identity_files as files
from src.image_backends.forge_controlnet import ControlNetCatalog, OpenPoseDispatchError
from src.image_backends.forge_controlnet_units import (
    KEYPOINTS_PROCESSOR_RES,
    RUNTIME_KEY,
    admit_units,
    apply_wire_units,
)
from tests.conditioning.openpose_fixtures_210 import png_bytes, write_controlnet_weights
from tests.conditioning.test_identity_units_cl0 import (
    FACEID,
    IID_ADAPTER,
    IID_CONTROLNET,
    PLUS_FACE,
    instantid,
    plus_face,
    pose,
)

POSE_MODEL = "xinsir_openpose_sdxl"
MODULES = [
    "None",
    "CLIP-ViT-H (IPAdapter)",
    "InsightFace+CLIP-H (IPAdapter)",
    "InsightFace (InstantID)",
    "instant_id_face_keypoints",
]


def _pin(root: str, relative: str, data: bytes) -> PinnedFile:
    return PinnedFile(root, relative, hashlib.sha256(data).hexdigest(), len(data))


class Install:
    """Tiny stand-ins for every pinned identity file, written into a fake ControlNet folder and a fake Forge data dir."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.controlnet = tmp_path / "webui" / "models" / "ControlNet"
        self.data = tmp_path / "forge-data"
        self.bytes: dict[tuple[str, str], bytes] = {}
        shared: dict[tuple[str, str], PinnedFile] = {}
        for key, model in list(IDENTITY_MODELS.items()):
            fakes = []
            for real in model.files:
                slot = (real.root, real.relative)
                if slot not in shared:
                    self.bytes[slot] = f"fake:{real.root}:{real.relative}".encode()
                    shared[slot] = _pin(real.root, real.relative, self.bytes[slot])
                fakes.append(shared[slot])
            monkeypatch.setitem(
                IDENTITY_MODELS, key, dataclasses.replace(model, files=tuple(fakes))
            )
        files.clear_verified_cache()
        self.pins = shared

    def path(self, root: str, relative: str) -> Path:
        if root == ROOT_CONTROLNET_DIR:
            return self.controlnet / relative
        return self.data.joinpath(*ident.FORGE_DATA_SUBDIRS[root], *relative.split("/"))

    def write_all(self) -> None:
        for (root, relative), data in self.bytes.items():
            target = self.path(root, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)


@pytest.fixture
def install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Install:
    result = Install(tmp_path, monkeypatch)
    result.write_all()
    return result


def frozen_of(tmp_path: Path, *raw_units: dict) -> FrozenControlNet:
    """The frozen envelope the compiler would write for authored units (real snapshots under ``tmp_path``)."""

    from src.conditioning.controlnet import FrozenUnit
    from src.conditioning.openpose_library import ValidatedImage, validate_image_bytes
    from src.conditioning.openpose_snapshot import write_snapshot

    units = []
    for index, raw in enumerate(raw_units):
        data = png_bytes(96 + index * 8, 96, (index * 40, 90, 120))
        width, height, fmt = validate_image_bytes(data)
        image = ValidatedImage(
            data, hashlib.sha256(data).hexdigest(), len(data), width, height, fmt
        )
        path = write_snapshot(image, tmp_path / "snap")
        units.append(
            FrozenUnit(
                raw["modality"],
                FrozenOpenPose(
                    asset=raw["asset"],
                    asset_sha256=image.sha256,
                    asset_size=image.size,
                    width=width,
                    height=height,
                    image_format=fmt,
                    snapshot_path=str(path),
                    model=raw["model"],
                    weight=raw["weight"],
                    guidance_start=raw["guidance_start"],
                    guidance_end=raw["guidance_end"],
                    control_mode=raw["control_mode"],
                    resize_mode=raw["resize_mode"],
                ),
                raw.get("preprocessor", "None"),
            )
        )
    return FrozenControlNet.from_config(FrozenControlNet(tuple(units)).to_config())


def catalog(models=None, modules=None) -> ControlNetCatalog:
    return ControlNetCatalog(
        models=tuple(
            models
            if models is not None
            else (PLUS_FACE, FACEID, IID_ADAPTER, IID_CONTROLNET, POSE_MODEL)
        ),
        modules=tuple(MODULES if modules is None else modules),
        version=3,
    )


# -- file verification (the refusal of missing or unpinned files) -----------------------------------------------------


def test_every_pinned_file_present_and_exact_is_verified(install: Install, tmp_path: Path) -> None:
    frozen = frozen_of(tmp_path, plus_face())
    result = files.verify_identity_files(
        frozen, controlnet_root=install.controlnet, forge_data_dir=install.data
    )
    assert {item["file"] for item in result["files_verified"]} == {
        "models/ControlNet/ip-adapter-plus-face_sdxl_vit-h.safetensors",
        "models/ControlNetPreprocessor/CLIP-ViT-H-14.safetensors",
    }
    assert all("sha256" in item and len(item["sha256"]) == 64 for item in result["files_verified"])
    assert str(tmp_path) not in repr(result)  # relative labels only, never a path


def test_a_job_without_identity_units_needs_no_files_and_no_forge_data_dir(tmp_path: Path) -> None:
    frozen = frozen_of(tmp_path, pose())
    assert files.verify_identity_files(frozen, controlnet_root=None, forge_data_dir=None) == {}

    def boom() -> Path:
        raise AssertionError("the data dir must not be resolved for a pose-only job")

    assert files.verify_for_backend(frozen, controlnet_root=None, data_dir_resolver=boom) == {}


@pytest.mark.parametrize(
    "root, relative, where",
    [
        (
            ROOT_CONTROLNET_DIR,
            "ip-adapter-plus-face_sdxl_vit-h.safetensors",
            "models/ControlNet/ip-adapter-plus-face",
        ),
        (
            ROOT_FORGE_PREPROCESSOR,
            "CLIP-ViT-H-14.safetensors",
            "models/ControlNetPreprocessor/CLIP-ViT-H-14",
        ),
    ],
)
def test_a_missing_file_refuses_before_dispatch_and_never_lets_forge_fetch_it(
    install, tmp_path, root, relative, where
) -> None:
    install.path(root, relative).unlink()
    with pytest.raises(OpenPoseDispatchError) as raised:
        files.verify_identity_files(
            frozen_of(tmp_path, plus_face()),
            controlnet_root=install.controlnet,
            forge_data_dir=install.data,
        )
    assert raised.value.code == files.CODE_IDENTITY_FILE
    assert where in str(raised.value) and "does not let Forge download" in str(raised.value)


def test_every_missing_file_is_named_at_once(install, tmp_path) -> None:
    for root, relative in list(install.bytes):
        if root == ROOT_FORGE_INSIGHTFACE:
            install.path(root, relative).unlink()
    with pytest.raises(OpenPoseDispatchError) as raised:
        files.verify_identity_files(
            frozen_of(tmp_path, *instantid()),
            controlnet_root=install.controlnet,
            forge_data_dir=install.data,
        )
    text = str(raised.value)
    assert text.count("antelopev2/") == 5 and "glintr100.onnx" in text


@pytest.mark.parametrize("damage", ["flip", "truncate", "extend"])
def test_an_altered_file_is_refused_by_size_or_hash(install, tmp_path, damage) -> None:
    target = install.path(ROOT_FORGE_PREPROCESSOR, "CLIP-ViT-H-14.safetensors")
    data = target.read_bytes()
    target.write_bytes(
        {"flip": bytes([data[0] ^ 1]) + data[1:], "truncate": data[:-1], "extend": data + b"x"}[
            damage
        ]
    )
    with pytest.raises(OpenPoseDispatchError, match="expected"):
        files.verify_identity_files(
            frozen_of(tmp_path, plus_face()),
            controlnet_root=install.controlnet,
            forge_data_dir=install.data,
        )


def test_a_same_stem_duplicate_in_the_controlnet_folder_is_ambiguous_and_refused(
    install, tmp_path
) -> None:
    duplicate = install.controlnet / "old" / "ip-adapter-plus-face_sdxl_vit-h.safetensors"
    duplicate.parent.mkdir()
    duplicate.write_bytes(b"another file Forge could load under the same name")
    with pytest.raises(OpenPoseDispatchError, match="missing \\(or ambiguous\\)"):
        files.verify_identity_files(
            frozen_of(tmp_path, plus_face()),
            controlnet_root=install.controlnet,
            forge_data_dir=install.data,
        )


def test_a_pickle_file_in_place_of_the_safetensors_is_not_an_identity_file(
    install, tmp_path
) -> None:
    safetensors = install.path(ROOT_CONTROLNET_DIR, "ip-adapter-plus-face_sdxl_vit-h.safetensors")
    safetensors.rename(safetensors.with_suffix(".bin"))
    with pytest.raises(OpenPoseDispatchError, match="missing"):
        files.verify_identity_files(
            frozen_of(tmp_path, plus_face()),
            controlnet_root=install.controlnet,
            forge_data_dir=install.data,
        )


def test_the_hash_is_read_once_and_again_only_after_the_file_changes(
    install, tmp_path, monkeypatch
) -> None:
    frozen = frozen_of(tmp_path, plus_face())
    calls: list[Path] = []
    real = files._sha256
    monkeypatch.setattr(files, "_sha256", lambda path: calls.append(path) or real(path))
    for _ in range(3):
        files.verify_identity_files(
            frozen, controlnet_root=install.controlnet, forge_data_dir=install.data
        )
    assert len(calls) == 2  # adapter + encoder, once each
    install.path(ROOT_FORGE_PREPROCESSOR, "CLIP-ViT-H-14.safetensors").write_bytes(
        install.bytes[(ROOT_FORGE_PREPROCESSOR, "CLIP-ViT-H-14.safetensors")]
    )
    files.verify_identity_files(
        frozen, controlnet_root=install.controlnet, forge_data_dir=install.data
    )
    assert len(calls) == 3


def test_an_unestablished_forge_data_dir_refuses(install, tmp_path) -> None:
    def no_owner() -> Path:
        raise RuntimeError("StableNew does not own the Forge process serving this endpoint")

    with pytest.raises(OpenPoseDispatchError, match="managed Forge"):
        files.verify_for_backend(
            frozen_of(tmp_path, plus_face()),
            controlnet_root=install.controlnet,
            data_dir_resolver=no_owner,
        )


# -- admission and wire ----------------------------------------------------------------------------------------------


def test_admission_requires_forge_to_advertise_the_exact_preprocessor(install, tmp_path) -> None:
    frozen = frozen_of(tmp_path, plus_face())
    with pytest.raises(OpenPoseDispatchError, match="does not advertise the identity preprocessor"):
        admit_units(
            frozen,
            catalog(modules=["None", "clip-vit-h (ipadapter)"]),
            controlnet_root=install.controlnet,
        )
    with pytest.raises(OpenPoseDispatchError, match="does not advertise"):
        admit_units(frozen, catalog(modules=["None"]), controlnet_root=install.controlnet)


def test_an_identity_only_job_needs_no_none_module_but_a_pose_unit_still_does(
    install, tmp_path
) -> None:
    modules = ["CLIP-ViT-H (IPAdapter)"]
    admitted = admit_units(
        frozen_of(tmp_path, plus_face()),
        catalog(modules=modules),
        controlnet_root=install.controlnet,
    )
    assert admitted.models == (PLUS_FACE,)
    assert admitted.evidence["units"][0]["modality_source"] == "documented_identity_model"
    write_controlnet_weights(install.controlnet / f"{POSE_MODEL}.safetensors")
    with pytest.raises(OpenPoseDispatchError, match="preprocessor None"):
        admit_units(
            frozen_of(tmp_path, plus_face(), pose()),
            catalog(modules=modules),
            controlnet_root=install.controlnet,
        )


def test_a_model_forge_does_not_list_is_refused(install, tmp_path) -> None:
    with pytest.raises(OpenPoseDispatchError, match="does not list"):
        admit_units(
            frozen_of(tmp_path, plus_face()),
            catalog(models=[POSE_MODEL]),
            controlnet_root=install.controlnet,
        )


def _wire(tmp_path: Path, install: Install, *raw_units: dict):
    frozen = frozen_of(tmp_path, *raw_units)
    write_controlnet_weights(install.controlnet / f"{POSE_MODEL}.safetensors")
    admission = admit_units(frozen, catalog(), controlnet_root=install.controlnet)
    config = {
        "controlnet_units": frozen.to_config(),
        RUNTIME_KEY: {"models": admission.models, "record": admission.record},
    }
    payload, evidence = apply_wire_units(config, {"prompt": "a portrait"})
    return frozen, payload["alwayson_scripts"]["ControlNet"]["args"], evidence


def test_the_wire_unit_runs_the_exact_preprocessor_on_the_reference_picture(
    install, tmp_path
) -> None:
    frozen, args, evidence = _wire(tmp_path, install, plus_face(), pose())
    identity, pose_unit = args
    assert identity["module"] == "CLIP-ViT-H (IPAdapter)" and identity["model"] == PLUS_FACE
    assert base64.b64decode(identity["image"]) == files_bytes(frozen.units[0])
    assert (
        identity["pixel_perfect"] is False
        and identity["save_detected_map"] is False
        and "processor_res" not in identity
    )
    assert pose_unit["module"] == "None" and pose_unit["model"] == POSE_MODEL
    assert [item["modality"] for item in evidence["units"]] == ["identity", "openpose"]
    assert evidence["units"][0]["preprocessor"] == "CLIP-ViT-H (IPAdapter)"


def test_instantid_is_two_units_with_the_keypoints_resolution_and_a_pose_unit_makes_three(
    install, tmp_path
) -> None:
    _frozen, args, _evidence = _wire(tmp_path, install, *instantid(), pose())
    assert [(item["module"], item["model"]) for item in args] == [
        ("InsightFace (InstantID)", IID_ADAPTER),
        ("instant_id_face_keypoints", IID_CONTROLNET),
        ("None", POSE_MODEL),
    ]
    assert args[1]["processor_res"] == KEYPOINTS_PROCESSOR_RES and "processor_res" not in args[0]


def test_faceid_names_the_insightface_preprocessor(install, tmp_path) -> None:
    from tests.conditioning.test_identity_units_cl0 import unit

    _frozen, args, _evidence = _wire(
        tmp_path, install, unit("identity", FACEID, "InsightFace+CLIP-H (IPAdapter)")
    )
    assert args[0]["module"] == "InsightFace+CLIP-H (IPAdapter)"


def test_the_envelope_contract_is_the_ordered_one(install, tmp_path) -> None:
    assert frozen_of(tmp_path, plus_face()).to_config()["contract"] == CONTRACT


def files_bytes(unit) -> bytes:
    from src.conditioning.openpose_snapshot import verify_frozen

    return verify_frozen(unit.image)
