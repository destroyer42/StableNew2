"""COMFY-FACEPASS PR 1: resize, padding, suppression and refusals of the CPU detector, with a fake session."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from src.pipeline import face_pass_detector as detector

pytest.importorskip("cv2")

ROOT = Path(__file__).resolve().parents[2]


class FakeSession:
    """Returns the given rows ``(cx, cy, w, h, score)`` in network-input pixels and remembers the input."""

    def __init__(self, *rows: tuple[float, float, float, float, float]) -> None:
        self.rows = np.array(rows, dtype=np.float32).reshape(-1, 5)
        self.blob: np.ndarray | None = None

    def get_inputs(self) -> list[Any]:
        return [SimpleNamespace(name="images")]

    def run(self, _outputs: None, feeds: dict[str, np.ndarray]) -> list[np.ndarray]:
        self.blob = feeds["images"]
        return [self.rows.T[None]]


def _spec() -> detector.DetectorSpec:
    return detector.load_specs()["face_yolov8n.pt"]


def test_a_wide_picture_is_resized_to_640_and_padded_to_a_multiple_of_32() -> None:
    picture = np.full((500, 1000, 3), 255, dtype=np.uint8)
    blob, geometry = detector.fit_picture(picture)
    # 1000 x 500 -> 640 x 320, which is already a multiple of 32: not padded to a square.
    assert blob.shape == (1, 3, 320, 640)
    assert (geometry.gain, geometry.left, geometry.top) == (0.64, 0, 0)
    assert blob.dtype == np.float32 and blob.max() == 1.0


def test_padding_is_grey_114_split_between_both_sides() -> None:
    picture = np.full((960, 700, 3), 255, dtype=np.uint8)
    blob, geometry = detector.fit_picture(picture)
    # 700 x 960 -> 467 x 640; 13 columns of padding, 6 on the left and 7 on the right.
    assert blob.shape == (1, 3, 640, 480)
    assert (geometry.left, geometry.top) == (6, 0)
    grey = np.float32(114 / 255)
    assert (blob[..., :6] == grey).all() and (blob[..., 473:] == grey).all()
    assert (blob[..., 6:473] == 1.0).all()


def test_a_small_picture_is_enlarged_and_channels_stay_rgb() -> None:
    picture = np.zeros((320, 320, 3), dtype=np.uint8)
    picture[..., 0] = 255
    blob, geometry = detector.fit_picture(picture)
    assert blob.shape == (1, 3, 640, 640) and geometry.gain == 2.0
    assert blob[0, 0].min() == 1.0 and blob[0, 1:].max() == 0.0


@pytest.mark.parametrize("shape", [(10, 10), (10, 10, 4), (0, 10, 3)])
def test_only_rgb_uint8_pictures_are_accepted(shape: tuple[int, ...]) -> None:
    with pytest.raises(ValueError):
        detector.fit_picture(np.zeros(shape, dtype=np.uint8))


def test_boxes_are_mapped_back_to_picture_pixels_and_clipped() -> None:
    session = FakeSession((106, 100, 100, 50, 0.9), (470, 630, 40, 40, 0.8))
    found = detector.FaceDetector(_spec(), session).detect(
        np.zeros((960, 700, 3), dtype=np.uint8), 0.5
    )
    gain = 640 / 960
    # 700 x 960 is placed 6 pixels in and mapped back with 7 (see the next test for why).
    assert found[0].box == pytest.approx(((56 - 7) / gain, 75 / gain, (156 - 7) / gain, 125 / gain))
    assert found[0].score == pytest.approx(0.9)
    assert found[1].box[2:] == (700.0, 960.0)


def test_boxes_map_back_with_the_offset_forge_uses() -> None:
    # 512 x 768 -> 427 x 640 in a 448 wide input: placed 10 pixels in, but Forge maps back with 11, taken from the
    # unrounded width 426.67. Without this every box sits about 1.2 picture pixels right of Forge's.
    session = FakeSession((111, 100, 20, 20, 0.9))
    face = detector.FaceDetector(_spec(), session)
    picture = np.zeros((768, 512, 3), dtype=np.uint8)
    geometry = detector.fit_picture(picture)[1]
    assert (geometry.left, geometry.back_left) == (10, 11)
    assert face.detect(picture, 0.5)[0].box[0] == pytest.approx((101 - 11) / geometry.gain)


def test_suppression_keeps_the_best_of_overlapping_boxes_and_sorts_by_score() -> None:
    session = FakeSession(
        (100, 100, 100, 100, 0.6),
        (102, 100, 100, 100, 0.9),  # overlaps the first by more than 0.7
        (140, 100, 100, 100, 0.7),  # overlaps the best by less than 0.7
        (400, 400, 50, 50, 0.8),
    )
    found = detector.FaceDetector(_spec(), session).detect(
        np.zeros((640, 640, 3), dtype=np.uint8), 0.25
    )
    assert [round(item.score, 2) for item in found] == [0.9, 0.8, 0.7]


def test_confidence_keeps_scores_at_or_above_it() -> None:
    session = FakeSession(
        (100, 100, 20, 20, 0.5), (300, 300, 20, 20, 0.25), (500, 500, 20, 20, 0.24)
    )
    picture = np.zeros((640, 640, 3), dtype=np.uint8)
    face = detector.FaceDetector(_spec(), session)
    assert len(face.detect(picture, 0.25)) == 2
    assert len(face.detect(picture, 0.5)) == 1
    assert face.detect(picture, 0.51) == []


def test_at_most_300_boxes() -> None:
    rows = [
        (float(5 + 12 * (i % 50)), float(5 + 12 * (i // 50)), 8.0, 8.0, 0.9) for i in range(350)
    ]
    found = detector.FaceDetector(_spec(), FakeSession(*rows)).detect(
        np.zeros((640, 640, 3), np.uint8), 0.5
    )
    assert len(found) == 300


def test_an_unexpected_output_shape_is_refused() -> None:
    geometry = detector.fit_picture(np.zeros((64, 64, 3), dtype=np.uint8))[1]
    with pytest.raises(detector.DetectorUnavailable) as raised:
        detector.decode(np.zeros((1, 6, 10)), 0.5, geometry)
    assert raised.value.reason == detector.REASON_OUTPUT


def _contract(tmp_path: Path, data: bytes = b"model") -> Path:
    path = tmp_path / "contract.json"
    document = {
        "schema": detector.CONTRACT_SCHEMA,
        "placement": "models/StableNewAux/face-pass-detectors",
        "detectors": {
            "face_yolov8n.pt": {
                "source_sha256": "0" * 64,
                "converted_name": "face_yolov8n.onnx",
                "converted_sha256": hashlib.sha256(data).hexdigest(),
            }
        },
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def _place(root: Path, data: bytes) -> None:
    folder = root / "models" / "StableNewAux" / "face-pass-detectors"
    folder.mkdir(parents=True)
    (folder / "face_yolov8n.onnx").write_bytes(data)


def test_the_session_is_built_from_the_verified_bytes(tmp_path: Path) -> None:
    _place(tmp_path, b"model")
    seen: list[bytes] = []

    def factory(data: bytes) -> FakeSession:
        seen.append(data)
        return FakeSession()

    loaded = detector.load_detector(
        "face_yolov8n.pt",
        webui_root=tmp_path,
        contract_path=_contract(tmp_path),
        session_factory=factory,
    )
    assert seen == [b"model"] and loaded.spec.model == "face_yolov8n.pt"


@pytest.mark.parametrize(
    ("model", "placed", "reason"),
    [
        ("hand_yolov8s.pt", b"model", detector.REASON_UNSUPPORTED),
        ("face_yolov8n.pt", None, detector.REASON_MISSING),
        ("face_yolov8n.pt", b"changed", detector.REASON_MISMATCH),
    ],
)
def test_refusals_never_build_a_session(
    tmp_path: Path, model: str, placed: bytes | None, reason: str
) -> None:
    if placed is not None:
        _place(tmp_path, placed)

    def factory(_data: bytes) -> FakeSession:
        raise AssertionError("no session for a refused detector")

    with pytest.raises(detector.DetectorUnavailable) as raised:
        detector.load_detector(
            model, webui_root=tmp_path, contract_path=_contract(tmp_path), session_factory=factory
        )
    assert raised.value.reason == reason


def test_no_webui_root_and_a_broken_contract_are_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(detector, "resolve_webui_root", lambda _root=None: None)
    with pytest.raises(detector.DetectorUnavailable) as raised:
        detector.load_detector("face_yolov8n.pt", contract_path=_contract(tmp_path))
    assert raised.value.reason == detector.REASON_NO_ROOT
    broken = tmp_path / "broken.json"
    broken.write_text("{}", encoding="utf-8")
    with pytest.raises(detector.DetectorUnavailable) as raised:
        detector.load_specs(broken)
    assert raised.value.reason == detector.REASON_CONTRACT


def test_the_contract_pins_the_same_sources_as_the_forge_runtime() -> None:
    runtime = json.loads(
        (ROOT / "config" / "managed_forge_runtime.json").read_text(encoding="utf-8")
    )
    specs = detector.load_specs()
    assert {name: spec.source_sha256 for name, spec in specs.items()} == runtime["detectors"][
        "files"
    ]
    for spec in specs.values():
        assert len(spec.converted_sha256) == 64 and int(spec.converted_sha256, 16) >= 0
        assert spec.placement.startswith("models/StableNewAux/")


def test_installed_detectors_are_the_files_with_their_pinned_hash(tmp_path, monkeypatch) -> None:
    from dataclasses import replace

    from src.pipeline import face_pass_detector as module

    data = b"a converted detector"
    pinned = {
        name: replace(spec, converted_sha256=hashlib.sha256(data).hexdigest())
        for name, spec in module.load_specs().items()
    }
    monkeypatch.setattr(module, "load_specs", lambda: pinned)
    assert module.installed_detectors(tmp_path) == ()
    for name in ("face_yolov8n.pt", "hand_yolov8n.pt"):
        path = tmp_path / pinned[name].placement / pinned[name].converted_name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    assert module.installed_detectors(tmp_path) == ("face_yolov8n.pt", "hand_yolov8n.pt")
    path.write_bytes(b"another file, seen although the first was accepted")
    assert module.installed_detectors(tmp_path) == ("face_yolov8n.pt",)
