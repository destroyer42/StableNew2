"""VIDEO-09A: cut one tracked face out of a clip and paste the repaired one back (StableNew's own ComfyUI nodes).

``StableNewFaceTrackCrop`` follows one face through the boxes of a core face detector (``MediaPipeFaceLandmarker``
``bboxes``), smooths the box over time and cuts a fixed square from every frame.  The core sampler repairs that square
clip; ``StableNewFacePaste`` puts it back through a feathered mask.  Frames without the face are left as they were.

Written for StableNew: detect, crop, repair at low denoise and paste back is the common face-detailer method; no code
was copied from any node pack (licence: StableNew's own).  The file imports nothing from ComfyUI and torch only inside the functions that need it, and its box and mask arithmetic is plain Python, so it is tested on CPU.
"""

from __future__ import annotations

_CATEGORY = "stablenew/finishing"
TRACK_TYPE = "STABLENEW_FACE_TRACK"
#: A detected face further than this many face sizes (per frame since the last sighting) is someone else.
_MAX_JUMP = 1.0


class FaceDetailRefused(ValueError):
    """The clip or its boxes cannot be used; the message says why."""


def _boxes_of(entry) -> list[dict]:
    if entry is None:
        return []
    return [entry] if isinstance(entry, dict) else list(entry)


def _centre_and_size(box: dict) -> tuple[float, float, float]:
    width, height = float(box["width"]), float(box["height"])
    return float(box["x"]) + width / 2, float(box["y"]) + height / 2, max(width, height)


def track_face(per_frame) -> list[tuple[float, float, float] | None]:
    """One ``(centre x, centre y, size)`` per frame for one face, ``None`` where it was not seen.

    The largest face of the first frame that has one is followed; after that the nearest face, if it is near enough."""

    track: list[tuple[float, float, float] | None] = []
    last: tuple[float, float, float] | None = None
    missed = 0
    for entry in per_frame:
        faces = [_centre_and_size(box) for box in _boxes_of(entry)]
        faces = [face for face in faces if face[2] > 0]
        chosen = None
        if faces and last is None:
            chosen = max(faces, key=lambda face: face[2])
        elif faces:
            chosen = min(
                faces, key=lambda face: (face[0] - last[0]) ** 2 + (face[1] - last[1]) ** 2
            )
            reach = _MAX_JUMP * max(last[2], chosen[2]) * (missed + 1)
            if (chosen[0] - last[0]) ** 2 + (chosen[1] - last[1]) ** 2 > reach**2:
                chosen = None
        if chosen is None:
            missed += 1
        else:
            last, missed = chosen, 0
        track.append(chosen)
    return track


def fill_gaps(track, max_gap: int):
    """``(boxes, seen)``: a box for every frame, and whether the face counts as there.

    Gaps of at most ``max_gap`` frames between two sightings are interpolated and count.  Other frames borrow the
    nearest box, so the cropped clip stays continuous, but do not count: nothing is pasted onto them."""

    known = [index for index, box in enumerate(track) if box is not None]
    if not known:
        raise FaceDetailRefused("face detail: no face was found in any frame of the clip")
    boxes, seen = [], []
    for index, box in enumerate(track):
        if box is not None:
            boxes.append(box)
            seen.append(True)
            continue
        before = max((k for k in known if k < index), default=None)
        after = min((k for k in known if k > index), default=None)
        if before is None or after is None:
            boxes.append(track[after if before is None else before])
            seen.append(False)
            continue
        t = (index - before) / (after - before)
        boxes.append(
            tuple(a + (b - a) * t for a, b in zip(track[before], track[after], strict=True))
        )
        seen.append(after - before - 1 <= max_gap)
    return boxes, seen


def moving_average(values, window: int) -> list[float]:
    """Centred average over ``window`` frames, the end values repeated past the ends."""

    half = max(int(window), 1) // 2
    last = len(values) - 1
    return [
        sum(values[min(max(index + step, 0), last)] for step in range(-half, half + 1))
        / (2 * half + 1)
        for index in range(len(values))
    ]


def square_boxes(boxes, *, width: int, height: int, padding: float, window: int):
    """Smoothed integer ``(x, y, side)`` squares inside the picture, ``padding`` face sizes across."""

    xs, ys, sizes = (moving_average([box[axis] for box in boxes], window) for axis in range(3))
    squares = []
    for x, y, size in zip(xs, ys, sizes, strict=True):
        side = min(max(round(size * padding), 1), width, height)
        left = min(max(round(x - side / 2), 0), width - side)
        top = min(max(round(y - side / 2), 0), height - side)
        squares.append((left, top, side))
    return squares


def paste_weights(seen, fade: int) -> list[float]:
    """1 where the face is, ramping down over ``fade`` frames towards a stretch without it; 0 on that stretch."""

    absent = [index for index, there in enumerate(seen) if not there]
    weights = []
    for index, there in enumerate(seen):
        if not there:
            weights.append(0.0)
            continue
        nearest = min((abs(index - other) for other in absent), default=fade + 1)
        weights.append(min(nearest / (fade + 1), 1.0))
    return weights


def feather_profile(side: int, feather: float) -> list[float]:
    """A side of the mask: a smooth ramp over ``feather * side`` pixels from each edge, 1 in the middle."""

    ramp = min(round(side * feather), side // 2)
    values = []
    for index in range(side):
        t = min((min(index, side - 1 - index) + 1) / (ramp + 1), 1.0)
        values.append(t * t * (3 - 2 * t))
    return values


def clip_length(frames: int) -> int:
    """The next length the Wan VAE takes (4n + 1)."""

    return (max(frames, 1) + 2) // 4 * 4 + 1


def _resize(picture, side: int):
    """``(height, width, channels)`` to ``(side, side, channels)``."""

    import torch  # imported here so the node file loads where torch is absent (CI)

    return (
        torch.nn.functional.interpolate(
            picture.movedim(-1, 0).unsqueeze(0),
            size=(side, side),
            mode="bilinear",
            align_corners=False,
            antialias=True,
        )
        .squeeze(0)
        .movedim(0, -1)
        .clamp(0.0, 1.0)
    )


def crop_face(images, boxes, *, size: int, padding: float, window: int, max_gap: int, fade: int):
    """The square clip to repair and the track that pastes it back."""

    import torch  # imported here so the node file loads where torch is absent (CI)

    frames, height, width = images.shape[0], images.shape[1], images.shape[2]
    per_frame = [boxes] if isinstance(boxes, dict) else list(boxes)
    if len(per_frame) != frames:
        raise FaceDetailRefused(
            f"face detail: {len(per_frame)} frames of face boxes for {frames} frames of clip"
        )
    filled, seen = fill_gaps(track_face(per_frame), max_gap)
    squares = square_boxes(filled, width=width, height=height, padding=padding, window=window)
    crops = [
        _resize(images[index, y : y + side, x : x + side], size)
        for index, (x, y, side) in enumerate(squares)
    ]
    crops += [crops[-1]] * (clip_length(frames) - frames)
    track = {
        "frame_size": (height, width),
        "squares": squares,
        "weights": paste_weights(seen, fade),
    }
    return torch.stack(crops), track


def paste_face(images, crops, track, *, feather: float):
    """``images`` with each repaired square blended back where it was cut; other pixels are untouched."""

    import torch  # imported here so the node file loads where torch is absent (CI)

    squares, weights = track["squares"], track["weights"]
    if tuple(images.shape[1:3]) != tuple(track["frame_size"]) or images.shape[0] != len(squares):
        raise FaceDetailRefused("face detail: the track was made from another clip")
    if crops.shape[0] < images.shape[0]:
        raise FaceDetailRefused(
            f"face detail: {crops.shape[0]} repaired frames for {images.shape[0]} frames of clip"
        )
    out = images.clone()
    for index, ((x, y, side), weight) in enumerate(zip(squares, weights, strict=True)):
        if weight <= 0:
            continue
        repaired = _resize(crops[index, ..., : images.shape[-1]], side).to(out)
        line = out.new_tensor(feather_profile(side, feather))
        mask = (torch.outer(line, line) * weight).unsqueeze(-1)
        region = out[index, y : y + side, x : x + side]
        out[index, y : y + side, x : x + side] = region + (repaired - region) * mask
    return out


class StableNewFaceTrackCrop:
    """A clip and its face boxes to a square clip of one face, its track, and the first square."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "bboxes": ("BOUNDING_BOX",),
                "size": ("INT", {"default": 512, "min": 128, "max": 1024, "step": 16}),
                "padding": ("FLOAT", {"default": 2.0, "min": 1.0, "max": 4.0, "step": 0.05}),
                "smoothing": ("INT", {"default": 9, "min": 1, "max": 61, "step": 2}),
                "max_gap": ("INT", {"default": 8, "min": 0, "max": 120}),
                "fade": ("INT", {"default": 4, "min": 0, "max": 60}),
            }
        }

    RETURN_TYPES = ("IMAGE", TRACK_TYPE, "IMAGE")
    RETURN_NAMES = ("crops", "track", "first_crop")
    FUNCTION = "apply"
    CATEGORY = _CATEGORY

    def apply(self, images, bboxes, size, padding, smoothing, max_gap, fade):
        crops, track = crop_face(
            images, bboxes, size=size, padding=padding, window=smoothing, max_gap=max_gap, fade=fade
        )
        return (crops, track, crops[:1])


class StableNewFacePaste:
    """The clip, the repaired square clip and the track to the clip with the face repaired."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "crops": ("IMAGE",),
                "track": (TRACK_TYPE,),
                "feather": ("FLOAT", {"default": 0.15, "min": 0.0, "max": 0.5, "step": 0.01}),
            }
        }

    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "apply"
    CATEGORY = _CATEGORY

    def apply(self, images, crops, track, feather):
        return (paste_face(images, crops, track, feather=feather),)


NODE_CLASS_MAPPINGS = {
    "StableNewFaceTrackCrop": StableNewFaceTrackCrop,
    "StableNewFacePaste": StableNewFacePaste,
}
NODE_DISPLAY_NAME_MAPPINGS = {
    "StableNewFaceTrackCrop": "StableNew track and crop a face",
    "StableNewFacePaste": "StableNew paste the face back",
}
