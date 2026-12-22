"""MATRIX-ADETAILER-KIND: the installed face models count as ``adetailer`` assets; absent ones still read as absent."""

from __future__ import annotations

from tools.matrix.inventory import face_model_folders, load_inventory


def test_face_model_files_are_adetailer_assets(tmp_path) -> None:
    snapshot = tmp_path / "snapshots" / "abc"
    snapshot.mkdir(parents=True)
    for name in ("face_yolov8n.pt", "hand_yolov8n.pt", "face_notes.txt"):
        (snapshot / name).write_bytes(b"x")

    inventory = load_inventory(face_folders=[tmp_path / "snapshots"])

    assert [asset.name for asset in inventory.of_kind("adetailer")] == ["face_yolov8n.pt"]


def test_no_face_model_stays_absent(tmp_path) -> None:
    assert load_inventory(face_folders=[tmp_path / "nowhere"]).of_kind("adetailer") == []


def test_the_folders_follow_the_hub_cache_setting_and_the_web_ui(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("HF_HUB_CACHE", str(tmp_path / "hub"))
    web_ui = tmp_path / "webui"
    (web_ui / "models").mkdir(parents=True)

    folders = face_model_folders(web_ui)

    assert tmp_path / "hub" / "models--Bingsu--adetailer" / "snapshots" in folders
