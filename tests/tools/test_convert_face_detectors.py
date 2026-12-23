"""COMFY-FACEPASS PR 1: the one-time conversion refuses before loading anything it should not, with a fake exporter."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from tools.runtime import convert_face_detectors as convert_tool


def _sources(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    source = tmp_path / "source"
    source.mkdir()
    pins = {}
    for name in convert_tool.MODELS:
        (source / name).write_bytes(name.encode())
        pins[name] = hashlib.sha256(name.encode()).hexdigest()
    return source, pins


def _exporter(loaded: list[Path]):
    def export(weights: Path) -> Path:
        loaded.append(weights)
        output = weights.with_suffix(".onnx")
        output.write_bytes(b"onnx:" + weights.read_bytes())
        return output

    return export


def test_only_copies_are_loaded_and_both_results_are_published(tmp_path: Path) -> None:
    source, pins = _sources(tmp_path)
    loaded: list[Path] = []
    results = convert_tool.convert(
        source, tmp_path / "work", tmp_path / "out", pins=pins, exporter=_exporter(loaded)
    )
    assert all(path.parent == (tmp_path / "work").resolve() for path in loaded)
    assert sorted(path.name for path in source.iterdir()) == sorted(pins)
    for name, entry in results.items():
        published = tmp_path / "out" / str(entry["converted_name"])
        assert entry["source_sha256"] == pins[name]
        assert hashlib.sha256(published.read_bytes()).hexdigest() == entry["converted_sha256"]


def test_a_source_with_another_hash_is_never_loaded(tmp_path: Path) -> None:
    source, pins = _sources(tmp_path)
    (source / "hand_yolov8n.pt").write_bytes(b"other")
    loaded: list[Path] = []
    with pytest.raises(convert_tool.ConversionError, match="pinned SHA-256"):
        convert_tool.convert(
            source, tmp_path / "work", tmp_path / "out", pins=pins, exporter=_exporter(loaded)
        )
    assert loaded == [] and not (tmp_path / "out").exists()


def test_existing_output_is_never_overwritten(tmp_path: Path) -> None:
    source, pins = _sources(tmp_path)
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "face_yolov8n.onnx").write_bytes(b"kept")
    loaded: list[Path] = []
    with pytest.raises(convert_tool.ConversionError, match="already converted"):
        convert_tool.convert(
            source, tmp_path / "work", tmp_path / "out", pins=pins, exporter=_exporter(loaded)
        )
    assert loaded == [] and (tmp_path / "out" / "face_yolov8n.onnx").read_bytes() == b"kept"


@pytest.mark.parametrize("folder", ["work", "out"])
def test_nothing_is_written_inside_the_source_folder(tmp_path: Path, folder: str) -> None:
    source, pins = _sources(tmp_path)
    work = source / "w" if folder == "work" else tmp_path / "work"
    out = source if folder == "out" else tmp_path / "out"
    with pytest.raises(convert_tool.ConversionError, match="outside the source folder"):
        convert_tool.convert(source, work, out, pins=pins, exporter=_exporter([]))


def test_ultralytics_is_told_to_install_and_download_nothing(tmp_path: Path) -> None:
    environment = convert_tool.offline_environment(tmp_path)
    assert environment["YOLO_AUTOINSTALL"] == "false" and environment["YOLO_OFFLINE"] == "true"
    assert environment["CUDA_VISIBLE_DEVICES"] == "-1"
    assert Path(environment["YOLO_CONFIG_DIR"]).parent == tmp_path
    assert (
        convert_tool.EXPORT_SETTINGS["simplify"] is False
        and convert_tool.EXPORT_SETTINGS["opset"] == 17
    )
    assert set(convert_tool.pinned_sources()) == set(convert_tool.MODELS)
