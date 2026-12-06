"""CL-0: identity units in the ordered ControlNet contract (pure; no files, no backend, no GPU)."""

from __future__ import annotations

import copy

import pytest

from src.assets.controlnet_identity import (
    IDENTITY_MODELS,
    METHOD_INSTANTID,
    identity_model,
    identity_model_problem,
)
from src.conditioning.controlnet import (
    CONTRACT,
    MAX_TOTAL_UNITS,
    MAX_UNITS,
    MODALITIES,
    UNIT_CONTRACT,
    FrozenControlNet,
    FrozenUnit,
    declaration_problems,
    enabled,
    parse_units,
)
from src.conditioning.openpose import OpenPoseDeclarationError, new_declaration
from src.conditioning.openpose_snapshot import FrozenOpenPose

PLUS_FACE = "ip-adapter-plus-face_sdxl_vit-h"
FACEID = "ip-adapter-faceid-plusv2_sdxl"
IID_ADAPTER = "instant-id_face-adapter_sdxl"
IID_CONTROLNET = "instant-id_controlnet_sdxl"
POSE_MODEL = "xinsir_openpose_sdxl"


def unit(modality: str, model: str, preprocessor: str, asset: str = "me.png", **extra) -> dict:
    return {
        **new_declaration(asset, model=model),
        "contract": UNIT_CONTRACT,
        "modality": modality,
        "preprocessor": preprocessor,
        **extra,
    }


def plus_face(**extra) -> dict:
    return unit("identity", PLUS_FACE, "CLIP-ViT-H (IPAdapter)", **extra)


def pose() -> dict:
    return {
        **new_declaration("pose.png", model=POSE_MODEL),
        "contract": UNIT_CONTRACT,
        "modality": "openpose",
    }


def instantid() -> list[dict]:
    return [
        unit("identity", IID_ADAPTER, "InsightFace (InstantID)"),
        unit("identity_keypoints", IID_CONTROLNET, "instant_id_face_keypoints"),
    ]


def decl(*units: dict) -> dict:
    return {"contract": CONTRACT, "units": list(units)}


def test_the_pose_modalities_and_their_cap_are_unchanged() -> None:
    assert MODALITIES == ("openpose", "canny", "depth") and MAX_UNITS == 2 and MAX_TOTAL_UNITS == 3
    assert len(parse_units(decl(pose(), {**pose(), "modality": "depth"}))) == 2
    three = decl(pose(), pose(), pose())
    assert "at most 3" not in " ".join(
        declaration_problems(three)
    )  # three pose units are refused on the pose cap
    assert declaration_problems(three)


@pytest.mark.parametrize(
    "raw",
    [
        decl(plus_face()),
        decl(unit("identity", FACEID, "InsightFace+CLIP-H (IPAdapter)")),
        decl(*instantid()),
        decl(plus_face(), pose()),
        decl(*instantid(), pose()),
    ],
)
def test_the_three_methods_alone_and_beside_a_pose_unit_are_admitted(raw) -> None:
    selections = parse_units(raw)
    assert declaration_problems(raw) == () and enabled(raw)
    assert [item.to_dict()["preprocessor"] for item in selections] == [
        u["preprocessor"] for u in raw["units"]
    ]


def test_a_pose_unit_still_refuses_any_preprocessor_but_none() -> None:
    bad = decl({**pose(), "preprocessor": "openpose_full"})
    assert any("pre-rendered map" in problem for problem in declaration_problems(bad))


@pytest.mark.parametrize(
    "mutate, fragment",
    [
        (
            lambda u: u.update(preprocessor="CLIP-ViT-H (IPAdapter) "),
            "exactly",
        ),  # free text, even a trailing space
        (lambda u: u.update(preprocessor="None"), "exactly"),
        (lambda u: u.update(preprocessor="InsightFace+CLIP-H (IPAdapter)"), "does not run model"),
        (
            lambda u: u.update(model="ip-adapter-faceid-plusv2_sdxl.bin"),
            "documented, hash-pinned",
        ),  # a pickle name
        (lambda u: u.update(model=POSE_MODEL), "documented, hash-pinned"),
        (lambda u: u.update(model=IID_CONTROLNET), "serves a identity_keypoints unit"),
        (lambda u: u.pop("preprocessor"), "exactly"),
    ],
)
def test_an_identity_unit_names_its_preprocessor_and_a_documented_model_exactly(
    mutate, fragment
) -> None:
    raw = decl(plus_face())
    mutate(raw["units"][0])
    problems = " ".join(declaration_problems(raw))
    assert fragment in problems, problems


def test_the_weight_and_guidance_rules_of_a_unit_apply_to_an_identity_unit_too() -> None:
    assert declaration_problems(decl(plus_face(weight=2.5)))
    assert declaration_problems(decl(plus_face(guidance_start=0.9, guidance_end=0.1)))


def test_instantid_travels_as_a_pair() -> None:
    adapter, keypoints = instantid()
    assert any(
        "both its face-adapter unit and its face-keypoints unit" in p
        for p in declaration_problems(decl(adapter))
    )
    assert declaration_problems(decl(keypoints))
    # A disabled half counts as absent, so a disabled pair is fine and a disabled half beside an enabled one is not.
    assert declaration_problems(decl(adapter, {**keypoints, "enabled": False}))
    assert (
        declaration_problems(decl({**adapter, "enabled": False}, {**keypoints, "enabled": False}))
        == ()
    )


def test_only_one_reference_adapter_and_four_units_are_never_admitted() -> None:
    assert declaration_problems(
        decl(plus_face(), unit("identity", FACEID, "InsightFace+CLIP-H (IPAdapter)"))
    )
    assert declaration_problems(decl(*instantid(), pose(), pose()))
    assert declaration_problems(decl(*instantid(), plus_face(), pose()))


def test_the_model_table_is_complete_and_consistent() -> None:
    assert {m.method for m in IDENTITY_MODELS.values()} == {
        "plus_face",
        "faceid_plus_v2",
        METHOD_INSTANTID,
    }
    for key, model in IDENTITY_MODELS.items():
        assert key == model.key and identity_model(f"folder/{key}.safetensors [abc123]") is model
        assert (
            model.files[0].relative.removesuffix(".safetensors").lower() == key
        )  # the adapter is the first file
        assert identity_model_problem(model.modality, key) == ""
        assert all(
            f.relative.endswith((".safetensors", ".onnx")) for f in model.files
        )  # no pickle file is ever pinned
    converted = [f for m in IDENTITY_MODELS.values() for f in m.files if f.upstream_sha256]
    assert len(converted) == 2 and all(f.sha256 != f.upstream_sha256 for f in converted)


def _frozen(raw: dict) -> dict:
    """A frozen unit record as the compiler writes it, for ``raw`` (an authored unit)."""

    digest = "a" * 64
    frozen = FrozenOpenPose(
        asset=raw["asset"],
        asset_sha256=digest,
        asset_size=10,
        width=64,
        height=64,
        image_format="PNG",
        snapshot_path=f"snap/{digest}.png",
        model=raw["model"],
        weight=raw["weight"],
        guidance_start=raw["guidance_start"],
        guidance_end=raw["guidance_end"],
        control_mode=raw["control_mode"],
        resize_mode=raw["resize_mode"],
    )
    return FrozenUnit(raw["modality"], frozen, raw.get("preprocessor", "None")).to_config()


def test_a_frozen_identity_record_round_trips_and_keeps_its_module() -> None:
    records = [_frozen(u) for u in (plus_face(), pose())]
    envelope = {"contract": CONTRACT, "units": records}
    frozen = FrozenControlNet.from_config(envelope)
    assert [(u.modality, u.module) for u in frozen.units] == [
        ("identity", "CLIP-ViT-H (IPAdapter)"),
        ("openpose", "None"),
    ]
    assert frozen.to_config() == envelope
    assert frozen.evidence()["units"][0]["preprocessor"] == "CLIP-ViT-H (IPAdapter)"
    assert (
        "image" in frozen.evidence()["units"][0] and "snapshot" not in frozen.evidence()["units"][0]
    )


@pytest.mark.parametrize(
    "mutate",
    [
        lambda units: units[0].update(preprocessor="None"),
        lambda units: units[0].update(preprocessor="CLIP-ViT-bigG (IPAdapter)"),
        lambda units: units[0].update(model="ip-adapter-plus-face_sdxl_vit-h.bin"),
        lambda units: units[0].update(model=""),
        lambda units: units[1].update(
            preprocessor="CLIP-ViT-H (IPAdapter)"
        ),  # a pose unit never carries a preprocessor
    ],
)
def test_a_tampered_frozen_identity_record_is_refused(mutate) -> None:
    units = [_frozen(plus_face()), _frozen(pose())]
    mutate(units)
    with pytest.raises(OpenPoseDeclarationError):
        FrozenControlNet.from_config({"contract": CONTRACT, "units": copy.deepcopy(units)})


def test_a_frozen_instantid_half_alone_is_refused() -> None:
    adapter, _keypoints = instantid()
    with pytest.raises(OpenPoseDeclarationError, match="both"):
        FrozenControlNet.from_config({"contract": CONTRACT, "units": [_frozen(adapter)]})
