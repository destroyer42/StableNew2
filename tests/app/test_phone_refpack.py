"""REFPACK-PHONE: the refpack section (the pose_set control is test_phone_pose_set), run-only row units and the read-only unit lines."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest

from src.app.phone_control import refpack
from src.app.phone_control.plan import ActionRefused
from src.app.phone_control.sections_packs import unit_lines
from src.conditioning import identity_unit
from src.conditioning.openpose_catalog import LibraryEntry, LibraryListing
from src.controller.app_controller_services.pack_draft_service import with_run_units
from src.pipeline.prompt_pack_parser import PackRow
from tests.helpers.review_gateway_fakes import validate_def


def _row(**extra):
    return PackRow((), "q", "s", (), (), (), **extra)


def _pictures(monkeypatch, names=("app_made/refpack_stand_yaw00.png", "faces/ann.png")):
    entries = tuple(
        LibraryEntry(name, 10, hashlib.sha256(name.encode()).hexdigest()) for name in names
    )
    monkeypatch.setattr(
        "src.conditioning.openpose_catalog.cached_listing",
        lambda registry: LibraryListing(entries=entries),
    )
    monkeypatch.setattr(refpack, "_registry_factory", lambda: SimpleNamespace(webui_root=None))
    return {name: entry.sha256 for name, entry in zip(names, entries, strict=True)}


def test_section_lists_pictures_by_digest_without_paths(monkeypatch):
    digests = _pictures(monkeypatch)
    body = refpack.section().body
    assert {p["digest"] for p in body["pictures"]} == set(digests.values())
    assert all("/" not in p["name"] for p in body["pictures"])
    assert body["face"] == {"model": identity_unit.DEFAULT_MODEL, "weight": 0.8}
    kinds = {p["name"]: p["kind"] for p in body["pictures"]}
    assert kinds == {"refpack_stand_yaw00.png": "pose", "ann.png": "library"}


def test_identity_references_folder_is_listed_for_faces(monkeypatch, tmp_path):
    _pictures(monkeypatch)
    folder = tmp_path / "identity_references"
    folder.mkdir()
    (folder / "me.png").write_bytes(b"not read as a picture, only hashed")
    (folder / "notes.txt").write_text("x")
    monkeypatch.setattr("src.conditioning.openpose_library.identity_reference_root", lambda: folder)
    body = refpack.section().body
    mine = [p for p in body["pictures"] if p["name"] == "me.png"]
    assert [p["kind"] for p in mine] == ["face"] and all(
        "notes" not in p["name"] for p in body["pictures"]
    )
    digest = mine[0]["digest"]
    face = refpack.row_units([{"row": 1, "kind": "face", "picture": digest}], (1,))[1][0]
    assert face["asset"] == "me.png"
    with pytest.raises(ActionRefused):  # a pose unit never reads the reference folder
        refpack.row_units([{"row": 1, "kind": "pose", "picture": digest}], (1,))


def test_row_units_make_face_first_then_pose(monkeypatch):
    digests = _pictures(monkeypatch)
    raw = [
        {"row": 2, "kind": "pose", "picture": digests["app_made/refpack_stand_yaw00.png"]},
        {"row": 2, "kind": "face", "picture": digests["faces/ann.png"]},
    ]
    face, pose = refpack.row_units(raw, (1, 2))[2]
    assert face["modality"] == "identity" and face["asset"] == "faces/ann.png"
    assert face["model"] == identity_unit.DEFAULT_MODEL and face["weight"] == 0.8
    assert pose["modality"] == "openpose"


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ([{"row": 1, "kind": "face", "picture": "0" * 64}], "choice_unavailable"),
        ([{"row": 9, "kind": "face", "picture": "0" * 64}], "setting_invalid"),
        ([{"row": 1, "kind": "hair", "picture": "0" * 64}], "setting_invalid"),
        ("x", "setting_invalid"),
    ],
)
def test_row_units_refusals(monkeypatch, raw, code):
    _pictures(monkeypatch)
    with pytest.raises(ActionRefused) as error:
        refpack.row_units(raw, (1, 2))
    assert error.value.detail == code


def test_run_units_go_before_the_rows_own_and_never_write_both_forms():
    face = identity_unit.new_identity_unit("faces/ann.png")
    legacy = {
        "contract": "openpose.v1", "enabled": True, "asset": "p/a.png", "model": "m", "weight": 1.0,
        "guidance_start": 0.0, "guidance_end": 1.0, "control_mode": "Balanced",
        "resize_mode": "Crop and Resize", "preprocessor": "None",
    }  # fmt: skip
    row = with_run_units(_row(conditioning=legacy), (face,))
    assert row.conditioning is None
    assert [u["modality"] for u in row.controlnet_units["units"]] == ["identity", "openpose"]


def test_unit_lines_show_type_model_weight_and_file_name_only():
    face = identity_unit.new_identity_unit("faces/ann.png")
    lines = unit_lines(_row(controlnet_units={"contract": "controlnet.v1", "units": [face]}))
    assert lines == [
        {
            "type": "identity",
            "model": identity_unit.DEFAULT_MODEL,
            "weight": 0.8,
            "picture": "ann.png",
        }
    ]
    assert unit_lines(_row()) == []


def test_a_legacy_openpose_row_is_listed_as_a_pose_unit_like_the_pc_editor_shows_it():
    legacy = {
        "contract": "openpose.v1", "enabled": True, "asset": "p/a.png", "model": "m", "weight": 0.6,
        "guidance_start": 0.0, "guidance_end": 1.0, "control_mode": "Balanced",
        "resize_mode": "Crop and Resize", "preprocessor": "None",
    }  # fmt: skip
    assert unit_lines(_row(conditioning=legacy)) == [
        {"type": "openpose", "model": "m", "weight": 0.6, "picture": "a.png"}
    ]
    face = identity_unit.new_identity_unit("faces/ann.png")
    both = unit_lines(
        _row(conditioning=legacy, controlnet_units={"contract": "controlnet.v1", "units": [face]})
    )
    assert [line["type"] for line in both] == ["identity", "openpose"]


# -- INSTANTID-USE: the face models, and InstantID's two units from one choice


def _controlnet(monkeypatch, folder, *models):
    folder.mkdir(exist_ok=True)
    for model in models:
        (folder / f"{model}.safetensors").write_bytes(b"x")
    monkeypatch.setattr(
        "src.conditioning.openpose_catalog.controlnet_folder", lambda _registry: folder
    )


def _face(digest, **extra):
    return [{"row": 1, "kind": "face", "picture": digest, **extra}]


def test_the_face_models_section_offers_instantid_or_names_the_missing_file(monkeypatch, tmp_path):
    _pictures(monkeypatch)
    _controlnet(monkeypatch, tmp_path / "cn", identity_unit.INSTANTID_MODEL)
    section = refpack.face_models_section()
    validate_def(section.body, "section_body_face_models")
    by_id = {model["id"]: model for model in section.body["models"]}
    instantid = by_id[identity_unit.INSTANTID_MODEL]
    assert (instantid["label"], instantid["available"]) == ("InstantID", False)
    assert instantid["missing"] == [
        f"models/ControlNet/{identity_unit.INSTANTID_KEYPOINTS_MODEL}.safetensors"
    ]
    assert instantid["cfg"] == 4.5 and instantid["values"] == {
        "weight": 0.6,
        "keypoints_weight": 0.7,
        "keypoints_start": 0.0,
        "keypoints_end": 0.6,
    }
    assert "values" not in by_id[identity_unit.DEFAULT_MODEL]

    _controlnet(monkeypatch, tmp_path / "cn", identity_unit.INSTANTID_KEYPOINTS_MODEL)
    models = refpack.face_models_section().body["models"]
    assert [m["available"] for m in models if m["label"] == "InstantID"] == [True]


def test_choosing_instantid_makes_both_units_and_the_numbers_can_be_changed(monkeypatch, tmp_path):
    digest = _pictures(monkeypatch)["faces/ann.png"]
    model = identity_unit.INSTANTID_MODEL
    with pytest.raises(ActionRefused) as error:  # its files are not there
        _controlnet(monkeypatch, tmp_path / "cn")
        refpack.row_units(_face(digest, model=model), (1,))
    assert error.value.detail == "choice_unavailable"

    _controlnet(monkeypatch, tmp_path / "cn", model, identity_unit.INSTANTID_KEYPOINTS_MODEL)
    units = refpack.row_units(_face(digest, model=model), (1,))[1]
    assert list(units) == identity_unit.new_identity_units("faces/ann.png", model=model)
    changed = {"weight": 0.5, "keypoints_end": 1}
    adapter, keypoints = refpack.row_units(_face(digest, model=model, values=changed), (1,))[1]
    assert (adapter["weight"], keypoints["weight"], keypoints["guidance_end"]) == (0.5, 0.7, 1.0)


@pytest.mark.parametrize(
    "extra",
    [
        {"values": {"weight": 0.5}},
        {"model": identity_unit.INSTANTID_MODEL, "values": {"weight": 9}},
        {"model": identity_unit.INSTANTID_MODEL, "values": {"weight": True}},
        {"model": identity_unit.INSTANTID_MODEL, "values": {"keypoints_start": 0.6}},
        {"model": identity_unit.INSTANTID_MODEL, "values": {"cfg": 4.5}},
        {"kind": "pose", "model": identity_unit.INSTANTID_MODEL},
    ],
)
def test_numbers_that_do_not_fit_are_refused(monkeypatch, tmp_path, extra):
    digest = _pictures(monkeypatch)["faces/ann.png"]
    both = (identity_unit.INSTANTID_MODEL, identity_unit.INSTANTID_KEYPOINTS_MODEL)
    _controlnet(monkeypatch, tmp_path / "cn", *both)
    with pytest.raises(ActionRefused) as error:
        refpack.row_units(_face(digest, **extra), (1,))
    assert error.value.detail == "setting_invalid"


def test_the_pictures_are_listed_by_name_with_numbers_in_order(monkeypatch):
    _pictures(monkeypatch, ("b/pose10.png", "z/Ann.png", "a/pose2.png"))
    names = [picture["name"] for picture in refpack.section().body["pictures"]]
    assert [name for name in names if name in ("pose10.png", "Ann.png", "pose2.png")] == [
        "Ann.png",
        "pose2.png",
        "pose10.png",
    ]
