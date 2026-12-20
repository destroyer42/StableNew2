"""REFPACK-PHONE: the pose_set control, the refpack section, run-only row units and the read-only unit lines."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest

from src.app.phone_control import refpack
from src.app.phone_control.plan import ActionRefused, ControlContext
from src.app.phone_control.sections_packs import unit_lines
from src.app.review_gateway_protocol import ControlRequest
from src.conditioning import identity_unit, pose_set_service
from src.conditioning.openpose_catalog import LibraryEntry, LibraryListing
from src.controller.app_controller_services.pack_draft_service import with_run_units
from src.pipeline.prompt_pack_parser import PackRow


def _row(**extra):
    return PackRow((), "q", "s", (), (), (), **extra)


def _request(**params):
    return ControlRequest("pose_set", "confirm", {}, params)


@pytest.fixture
def library(tmp_path, monkeypatch):
    registry = SimpleNamespace(webui_root=str(tmp_path))
    monkeypatch.setattr(refpack, "_registry_factory", lambda: registry)
    monkeypatch.setattr(
        "src.conditioning.openpose_catalog.refresh_listing", lambda reg: LibraryListing()
    )
    return tmp_path


def test_pose_set_matches_pc_service_byte_for_byte(library, tmp_path_factory):
    compiled = refpack.HANDLER.compile(
        ControlContext(), _request(bodies=["stand"], angles=[[0, 0], [30, 0]]), None, lambda: 1
    )
    assert compiled.apply is not None and compiled.records == ()
    answer = compiled.apply("r1")
    assert answer["written"] == 2 and len(answer["identities"]) == 2
    other = tmp_path_factory.mktemp("pc")
    pose_set_service.make_pose_set(
        ["stand"],
        [(0, 0), (30, 0)],
        registry_factory=lambda: SimpleNamespace(webui_root=str(other)),
    )
    for identity in answer["identities"]:
        phone = library.joinpath("models", "OpenPose", *identity.split("/")).read_bytes()
        pc = other.joinpath("models", "OpenPose", *identity.split("/")).read_bytes()
        assert phone == pc
    again = compiled.apply("r1")  # idempotent: nothing is rewritten
    assert again["written"] == 0 and again["present"] == 2


@pytest.mark.parametrize(
    "params", [{"bodies": ["nobody"]}, {"bodies": "stand"}, {"angles": [[1]]}, {"angles": [[7, 0]]}]
)
def test_pose_set_refuses_a_choice_outside_the_set(library, params):
    with pytest.raises(ActionRefused):
        refpack.HANDLER.compile(ControlContext(), _request(**params), None, lambda: 1)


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
    assert len(body["bodies"]) == 6 and len(body["angles"]) == 15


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
