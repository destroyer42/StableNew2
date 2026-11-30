"""VUX-10: the keypoints API over the contained worker, the cache and the faces fallback.

The DWPose worker is stubbed (in-process ``run_job`` with a fake backend, or a fake keypoints seam): no ONNX
model runs and no model file is needed.  The YuNet case runs the bundled detector on a drawn face where OpenCV is
installed.
"""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image

from src.conditioning.reference_map import pose, providers, worker
from src.conditioning.reference_map.contracts import (
    CODE_TIMEOUT,
    ProviderUnavailable,
    ReferenceMapError,
)
from src.video import auto_fit
from src.video.auto_fit_detection import (
    DWPOSE_MISSING_NOTE,
    AutoFitDetector,
    dwpose_identity,
    run_yunet,
)
from src.video.motion_alignment import ORIGIN_DETECTED_FACES, FrameSize
from tests.assets.readiness_fixtures_130 import make_registry
from tests.conditioning.test_reference_map_service_230 import (
    InProcessRunner,
    _pose_catalog,
    _pose_files,
)

SIZE = FrameSize(96, 160)
FACE_FIXTURE = Path(__file__).parent / "fixtures" / "vux10_drawn_face.png"
needs_cv2 = pytest.mark.skipif(
    importlib.util.find_spec("cv2") is None,
    reason="OpenCV is not installed, so the bundled YuNet face detector cannot run",
)


def _person(offset: float = 0.0) -> pose.PosePerson:
    points, scores = np.zeros((pose.KEYPOINTS, 2)), np.zeros(pose.KEYPOINTS)
    for joint, point in {
        0: (48, 30),
        5: (62, 60),
        6: (34, 60),
        11: (58, 100),
        12: (38, 100),
    }.items():
        points[joint], scores[joint] = (point[0] + offset, point[1]), 0.9
    return pose.PosePerson(points, scores, 0.9, (20.0, 20.0, 80.0, 140.0))


def _png(color: tuple[int, int, int] = (10, 20, 30), size: tuple[int, int] = (96, 160)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


class Stubs:
    """Records every detector call; nothing is loaded."""

    def __init__(self, *, error: Exception | None = None, faces: Any = None) -> None:
        self.batches: list[int] = []
        self.face_calls = 0
        self.loaded: list[list[int]] = []
        self.error = error
        self.face_boxes = faces

    def keypoints(self, images, cancel):
        self.batches.append(len(images))
        if self.error is not None:
            raise self.error
        return [(_person(),) for _ in images]

    def faces(self, images):
        self.face_calls += 1
        return [self.face_boxes for _ in images]

    def frames(self, wanted):
        self.loaded.append(list(wanted))
        return {index: Image.new("RGB", (96, 160), (index, 0, 0)) for index in wanted}


def _detector(stubs: Stubs, root: str = "") -> AutoFitDetector:
    return AutoFitDetector(
        keypoints=stubs.keypoints,
        faces=stubs.faces,
        library_root=lambda: root,
        identity=lambda: "dwpose-test",
    )


def _fit(detector: AutoFitDetector, stubs: Stubs, driver: Path, **kw: Any) -> auto_fit.AutoFit:
    return detector.fit(
        source_png=_png(),
        driver_path=str(driver),
        driver_frames=(0, 1, 2),
        load_frames=stubs.frames,
        driver=SIZE,
        target=SIZE,
        **kw,
    )


@pytest.fixture
def driver(tmp_path: Path) -> Path:
    path = tmp_path / "driver.mp4"
    path.write_bytes(b"not decoded here: the frames are injected")
    return path


# ------------------------------------------------------------------ the keypoints API


def test_keypoints_come_from_one_contained_job_with_the_models_staged_once(tmp_path: Path) -> None:
    registry = make_registry(tmp_path)
    catalog = _pose_catalog(_pose_files(registry))
    seen: list[tuple[tuple[int, int], ...]] = []

    def backend(request, rgb, job_dir):
        extras = worker._extra_images(request, job_dir)
        seen.append(tuple(image.shape[:2] for image in (rgb, *extras)))
        one = pose.people_to_payload([_person()], rgb.shape[1], rgb.shape[0])["people"]
        two = pose.people_to_payload([_person(3.0)], 40, 30)["people"]
        return {"people": one, "extra_people": [two], "runtime": {"onnxruntime": "fake"}}

    runner = InProcessRunner({"pose": backend})
    provider = providers.PoseProvider()
    provider.availability = lambda: ()  # type: ignore[method-assign]
    real = providers.auxiliary.verify_resource

    def verify(registry_, modality, **kw):
        return real(registry_, modality, catalog=catalog, **kw)

    context = providers.Context(registry, lambda: False, runner=runner, temp_root=str(tmp_path))
    providers.auxiliary.verify_resource = verify  # type: ignore[assignment]
    try:
        found = provider.keypoints(
            [np.zeros((64, 96, 3), np.uint8), np.zeros((30, 40, 3), np.uint8)], context
        )
    finally:
        providers.auxiliary.verify_resource = real
    assert len(runner.calls) == 1 and seen == [((64, 96), (30, 40))]
    assert runner.calls[0]["env"]["CUDA_VISIBLE_DEVICES"] == "-1"
    assert [len(people) for people in found.people] == [1, 1]
    assert found.people[0][0].box == (20.0, 20.0, 80.0, 140.0)
    assert found.people[1][0].points[0][0] == pytest.approx(51.0)
    assert list(tmp_path.glob("stablenew-refmap-*")) == []  # the staging is removed


def test_keypoints_without_the_files_refuse_and_nothing_is_started(tmp_path: Path) -> None:
    registry = make_registry(tmp_path)
    runner = InProcessRunner({})
    provider = providers.PoseProvider()
    provider.availability = lambda: ()  # type: ignore[method-assign]
    context = providers.Context(registry, lambda: False, runner=runner)
    with pytest.raises(ProviderUnavailable):
        provider.keypoints([np.zeros((64, 64, 3), np.uint8)], context)
    assert runner.calls == []


def test_the_worker_refuses_a_truncated_extra_image(tmp_path: Path) -> None:
    (tmp_path / "source_1.rgb").write_bytes(b"\0" * 10)
    with pytest.raises(ReferenceMapError):
        worker._extra_images({"extra": [{"width": 4, "height": 4}]}, tmp_path)


def test_a_box_survives_the_payload_and_a_bad_one_is_refused() -> None:
    payload = pose.people_to_payload([_person()], 96, 160)
    restored = pose.people_from_payload(json.loads(json.dumps(payload)))
    assert restored[0].box == (20.0, 20.0, 80.0, 140.0)
    payload["people"][0]["box"] = [1, 2, 3]
    with pytest.raises(ReferenceMapError):
        pose.people_from_payload(payload)


# ------------------------------------------------------------------ the cache


def test_a_driver_is_analysed_once_and_cached_under_the_library_root(
    tmp_path: Path, driver: Path
) -> None:
    root = tmp_path / "library"
    root.mkdir()
    first = Stubs()
    result = _fit(_detector(first, str(root)), first, driver)
    assert result.intent is not None
    assert first.batches == [4] and first.loaded == [[0, 1, 2]]  # your picture and three frames
    assert len(list((root / "keypoints").rglob("*.json"))) == 4
    again = Stubs()  # a new run: nothing is detected or decoded again
    cached = _fit(_detector(again, str(root)), again, driver)
    assert cached.intent == result.intent and again.batches == [] and again.loaded == []
    changed = Stubs()
    driver.write_bytes(b"another clip")
    _fit(_detector(changed, str(root)), changed, driver)
    assert changed.batches == [3]  # your picture is still known; the new driver is not


def test_without_a_library_folder_results_are_kept_for_the_run_only(
    tmp_path: Path, driver: Path
) -> None:
    stubs = Stubs()
    detector = _detector(stubs)
    _fit(detector, stubs, driver)
    _fit(detector, stubs, driver)
    assert stubs.batches == [4]
    assert list(tmp_path.rglob("*.json")) == []


def test_a_damaged_cache_entry_is_analysed_again(tmp_path: Path, driver: Path) -> None:
    root = tmp_path / "library"
    root.mkdir()
    stubs = Stubs()
    _fit(_detector(stubs, str(root)), stubs, driver)
    for entry in (root / "keypoints").rglob("*.json"):
        entry.write_text("{not json", encoding="utf-8")
    again = Stubs()
    assert _fit(_detector(again, str(root)), again, driver).intent is not None
    assert again.batches == [4]


def test_the_identity_changes_with_the_pinned_model_bytes() -> None:
    assert dwpose_identity().startswith("dwpose-onnx-v1-")
    assert len(dwpose_identity().rsplit("-", 1)[1]) == 12


# ------------------------------------------------------------------ the outline, fallback and failures


def test_the_outline_is_the_most_prominent_person_and_silent_without_dwpose() -> None:
    stubs = Stubs()
    outline = _detector(stubs).outline(_png(), size=SIZE)
    assert outline is not None and (outline.left, outline.bottom) == (20.0, 140.0)
    missing = Stubs(error=ProviderUnavailable("no", reasons=("resource_missing:pose_estimator",)))
    assert _detector(missing).outline(_png(), size=SIZE) is None


def test_missing_dwpose_files_give_the_faces_fit_and_the_message(driver: Path) -> None:
    stubs = Stubs(
        error=ProviderUnavailable("no", reasons=("resource_missing:pose_estimator",)),
        faces=[{"x": 30, "y": 20, "w": 30, "h": 36, "confidence": 0.9}],
    )
    result = _fit(_detector(stubs), stubs, driver)
    assert result.intent is not None and result.intent.origin == ORIGIN_DETECTED_FACES
    assert result.message == auto_fit.FACES_LABEL
    assert DWPOSE_MISSING_NOTE in result.warnings and "never downloads" in result.text
    assert stubs.face_calls == 1 and result.outline is None


def test_a_timed_out_run_says_so_and_never_turns_into_a_face_fit(driver: Path) -> None:
    stubs = Stubs(error=ReferenceMapError(CODE_TIMEOUT, "The model took too long and was stopped."))
    result = _fit(_detector(stubs), stubs, driver)
    assert result.intent is None and "took too long" in result.message
    assert stubs.face_calls == 0


@needs_cv2
def test_the_bundled_yunet_finds_the_drawn_face_and_fits_it(driver: Path) -> None:
    with Image.open(FACE_FIXTURE) as handle:
        face = handle.convert("RGB")
    found = run_yunet([face])
    assert len(found) == 1 and len(found[0]) == 1 and found[0][0]["confidence"] >= 0.6
    size = FrameSize(*face.size)
    buffer = io.BytesIO()
    face.save(buffer, format="PNG")
    detector = AutoFitDetector(
        keypoints=Stubs(error=ProviderUnavailable("no", reasons=("test",))).keypoints,
        library_root=lambda: "",
    )
    result = detector.fit(
        source_png=buffer.getvalue(),
        driver_path=str(driver),
        driver_frames=(0,),
        load_frames=lambda wanted: dict.fromkeys(wanted, face),
        driver=size,
        target=size,
    )
    assert result.intent is not None and result.intent.origin == ORIGIN_DETECTED_FACES
    assert result.intent.scale == pytest.approx(1.0, abs=0.01)
    assert (result.intent.translate_x, result.intent.translate_y) == pytest.approx((0, 0), abs=1.0)
