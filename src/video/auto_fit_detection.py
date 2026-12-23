"""Run the detectors behind "Fit to my subject" and cache what DWPose found (VUX-10; VIDEO-UX 7.2).

The blocking half of ``auto_fit``: call it from a worker, never from Tk.  DWPose runs on the CPU in the contained
reference-map worker (nothing is downloaded); when it is not installed or cannot run here, the repository's YuNet
face detector is used instead and the result says so.  A cancelled, timed-out or failed DWPose run is reported as
such: it never silently becomes a face fit.

Keypoints are cached per (image or driver SHA-256, frame index, detector identity) in ``keypoints/`` under the
Motion Library folder, so a driver is analysed once.  Without a library folder they are kept for this run only.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import tempfile
import threading
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from src.assets.resource_catalog import load_catalog
from src.conditioning.reference_map import pose
from src.conditioning.reference_map.contracts import (
    CODE_CANCELLED,
    ProviderUnavailable,
    ReferenceMapError,
)
from src.conditioning.reference_map.source import oriented_digest
from src.utils.atomic_io import atomic_write_json
from src.video import auto_fit
from src.video.motion_alignment import FrameSize, Rect
from src.video.motion_library.config import load_library_root

logger = logging.getLogger(__name__)

CACHE_DIRNAME = "keypoints"
CACHE_SCHEMA = "stablenew.keypoints-cache.v1"
_MEMO_LIMIT = 64
_HASH_CHUNK = 1024 * 1024

DWPOSE_MISSING_NOTE = (
    "DWPose isn't installed or can't run here, so faces were used. Debug Hub, Model Resources lists "
    "the files; StableNew never downloads models."
)

People = tuple[pose.PosePerson, ...]
Keypoints = Callable[[Sequence[np.ndarray], "threading.Event | None"], Sequence[People]]
Faces = Callable[[Sequence[Image.Image]], list[list[dict[str, Any]]]]
LoadFrames = Callable[[Sequence[int]], Mapping[int, Image.Image]]


def run_dwpose(images: Sequence[np.ndarray], cancel: threading.Event | None) -> Sequence[People]:
    """One contained DWPose job over ``images`` (the pinned files are verified and staged first)."""

    from src.assets import AssetRegistry
    from src.conditioning.reference_map.providers import Context, detect_keypoints

    context = Context(AssetRegistry(), cancel.is_set if cancel is not None else lambda: False)
    return detect_keypoints(images, context).people


def run_yunet(images: Sequence[Image.Image]) -> list[list[dict[str, Any]]]:
    """The faces of each image from the bundled YuNet detector (CPU)."""

    from src.refinement.detectors.opencv_face_detector import OpenCvFaceDetector

    detector = OpenCvFaceDetector()
    found = []
    with tempfile.TemporaryDirectory(prefix="stablenew-faces-") as directory:
        for index, image in enumerate(images):
            path = Path(directory) / f"frame_{index}.png"
            image.save(path)
            found.append([dict(face) for face in detector.detect_faces(path)])
    return found


def dwpose_identity() -> str:
    """The method and the pinned model bytes: a different DWPose never answers from the old cache."""

    resource = next((r for r in load_catalog().resources if r.id == "dwpose-onnx"), None)
    pins = sorted(d for f in (resource.files if resource else ()) for d in f.pinned_digests)
    digest = hashlib.sha256("\n".join(pins).encode()).hexdigest()[:12]
    return f"{pose.METHOD_ID}-v{pose.METHOD_VERSION}-{digest}"


def _file_sha256(path: Path, cancel: threading.Event | None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(_HASH_CHUNK):
            if cancel is not None and cancel.is_set():
                raise ReferenceMapError(CODE_CANCELLED, "Cancelled.")
            digest.update(chunk)
    return digest.hexdigest()


def _decode(png: bytes) -> Image.Image:
    with Image.open(io.BytesIO(png)) as handle:
        return handle.convert("RGB")


class AutoFitDetector:
    """The detectors and the keypoint cache.  Every seam is injectable; the defaults are the real ones."""

    def __init__(
        self,
        *,
        keypoints: Keypoints = run_dwpose,
        faces: Faces = run_yunet,
        library_root: Callable[[], str] = load_library_root,
        identity: Callable[[], str] = dwpose_identity,
    ) -> None:
        self._keypoints = keypoints
        self._faces = faces
        self._library_root = library_root
        self._identity = identity
        self._lock = threading.Lock()
        self._memo: dict[tuple[str, int, str], People] = {}

    # ------------------------------------------------------------------ the cache

    def _cache_path(self, key: tuple[str, int, str]) -> Path | None:
        root = str(self._library_root() or "")
        if not root or not Path(root).is_dir():
            return None  # no library folder (or its drive is away): keep results for this run only
        sha, frame, detector = key
        return Path(root) / CACHE_DIRNAME / sha[:2] / f"{sha}_{frame}_{detector}.json"

    def _read(self, key: tuple[str, int, str], size: tuple[int, int]) -> People | None:
        with self._lock:
            found = self._memo.get(key)
        if found is not None:
            return found
        path = self._cache_path(key)
        if path is None:
            return None
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
            if document["schema"] != CACHE_SCHEMA or [document["width"], document["height"]] != [
                *size
            ]:
                return None
            people = pose.people_from_payload(document)
        except (OSError, ValueError, KeyError, TypeError, ReferenceMapError):
            return None  # absent or unreadable: analyse again
        self._remember(key, people)
        return people

    def _remember(self, key: tuple[str, int, str], people: People) -> None:
        with self._lock:
            if len(self._memo) >= _MEMO_LIMIT:
                self._memo.pop(next(iter(self._memo)))
            self._memo[key] = people

    def _store(self, key: tuple[str, int, str], size: tuple[int, int], people: People) -> None:
        self._remember(key, people)
        path = self._cache_path(key)
        if path is None:
            return
        document = {"schema": CACHE_SCHEMA, **pose.people_to_payload(people, *size)}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(path, document)
        except OSError as exc:
            logger.warning("Could not cache detected keypoints: %s", type(exc).__name__)

    # ------------------------------------------------------------------ detection

    def outline(
        self, source_png: bytes, *, size: FrameSize, cancel: threading.Event | None = None
    ) -> Rect | None:
        """Where the person in your picture is, or ``None`` (also when DWPose cannot run: no face stands in)."""

        try:
            image = _decode(source_png)
            key = (oriented_digest(np.asarray(image)), 0, self._identity())
            people = self._read(key, image.size)
            if people is None:
                people = tuple(self._keypoints([np.asarray(image)], cancel)[0])
                self._store(key, image.size, people)
        except (ReferenceMapError, OSError, ValueError) as exc:
            logger.debug("No automatic outline: %s", getattr(exc, "reasons", type(exc).__name__))
            return None
        return auto_fit.outline_of(people, size)

    def fit(
        self,
        *,
        source_png: bytes,
        driver_path: str,
        driver_frames: Sequence[int],
        load_frames: LoadFrames,
        driver: FrameSize,
        target: FrameSize,
        mirror: bool = False,
        cancel: threading.Event | None = None,
        known: Callable[[int], People] | None = None,
    ) -> auto_fit.AutoFit:
        """Detect on your picture and the driver's first used frames, then fit.  Never raises for a detector.

        ``known`` gives the people of a driver frame the app drew itself, so only your picture is analysed."""

        try:
            source = _decode(source_png)
            try:
                found = self._people(
                    source, driver_path, driver_frames, load_frames, driver, cancel, known
                )
            except ProviderUnavailable:
                return self._fit_faces(source, driver_frames, load_frames, driver, target, mirror)
            return auto_fit.fit_people(
                found[0], found[1:], driver=driver, target=target, mirror=mirror
            )
        except ReferenceMapError as exc:
            return auto_fit.AutoFit(
                None, "" if exc.code == CODE_CANCELLED else f"Couldn't detect: {exc.message}"
            )
        except (OSError, ValueError, RuntimeError, KeyError) as exc:
            return auto_fit.AutoFit(None, f"Couldn't detect: {exc}")

    def _people(
        self,
        source: Image.Image,
        driver_path: str,
        driver_frames: Sequence[int],
        load_frames: LoadFrames,
        driver: FrameSize,
        cancel: threading.Event | None,
        known: Callable[[int], People] | None = None,
    ) -> list[People]:
        """``[your picture, driver frame, ...]``; whatever is not cached is analysed in one worker job."""

        detector = self._identity()
        driver_sha = _file_sha256(Path(driver_path), cancel)
        keys = [(oriented_digest(np.asarray(source)), 0, detector)]
        keys += [(driver_sha, int(frame), detector) for frame in driver_frames]
        sizes = [source.size] + [(driver.width, driver.height)] * len(driver_frames)
        if known is None:
            found = [self._read(key, size) for key, size in zip(keys, sizes, strict=True)]
        else:
            found = [self._read(keys[0], sizes[0]), *(known(int(f)) for f in driver_frames)]
        missing = [i for i, people in enumerate(found) if people is None]
        if missing:
            wanted = [keys[i][1] for i in missing if i > 0]
            frames = load_frames(wanted) if wanted else {}
            images = [source if i == 0 else frames[keys[i][1]] for i in missing]
            detected = self._keypoints(
                [np.asarray(image.convert("RGB")) for image in images], cancel
            )
            for i, people in zip(missing, detected, strict=True):
                found[i] = tuple(people)
                self._store(keys[i], sizes[i], tuple(people))
        return [people if people is not None else () for people in found]

    def _fit_faces(
        self,
        source: Image.Image,
        driver_frames: Sequence[int],
        load_frames: LoadFrames,
        driver: FrameSize,
        target: FrameSize,
        mirror: bool,
    ) -> auto_fit.AutoFit:
        frames = load_frames(list(driver_frames))
        found = self._faces([source, *(frames[i] for i in driver_frames)])
        result = auto_fit.fit_faces(
            found[0], found[1:], driver=driver, target=target, mirror=mirror
        )
        return auto_fit.AutoFit(
            result.intent, result.message, warnings=(*result.warnings, DWPOSE_MISSING_NOTE)
        )


__all__ = [
    "CACHE_DIRNAME",
    "CACHE_SCHEMA",
    "DWPOSE_MISSING_NOTE",
    "AutoFitDetector",
    "dwpose_identity",
    "run_dwpose",
    "run_yunet",
]
