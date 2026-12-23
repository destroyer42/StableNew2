"""Which parts of a picture a face or hand pass redraws, at which size, and how the result goes back (COMFY-FACEPASS).

Pure functions over PIL images: no engine call, no file access. They follow steps 2 to 5 and 7 of
``docs/work_packages/COMFY-FACEPASS_design.md`` and reproduce what the Forge pass does with the same detector boxes, so
that only the redraw itself differs between the two engines:

* boxes are filtered by area over picture area (both limits included), then the ``k`` best are kept. With ``k`` = 0
  every box stays **in the order given** (the detector's, best score first);
* a mask is the filled box, its far edges included, then dilated or eroded with a square kernel; empty masks drop out;
* ``Merge`` joins the masks into one;
* the redraw size of mask ``j`` comes from box ``j`` of the filtered list, also after a merge or a dropped mask;
* the crop is the blurred mask's bounding box, padded, widened to the redraw shape and kept inside the picture. Where
  the picture is too small for that shape, the crop is resized to fit and its edge rows or columns are stretched over
  the rest, which :func:`paste_back` cuts off again;
* the redrawn crop is laid under the untouched picture through the blurred mask.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageOps

Box = tuple[float, float, float, float]
Size = tuple[int, int]
CropBox = tuple[int, int, int, int]

#: The redraw keeps about this many pixels, in the shape of the detected box.
REDRAW_PIXELS = 1024 * 1024
_REDRAW_STEP = 64
_MERGE_NONE = "None"
_MERGE = "Merge"
_BY_AREA = "Area"
_BY_CONFIDENCE = "Confidence"


class FacePassRegionError(ValueError):
    """These boxes or settings cannot be turned into redraw regions."""


@dataclass(frozen=True, slots=True)
class Region:
    """One redraw: the picture-sized mask before blurring, and the size the crop is redrawn at."""

    mask: Image.Image
    redraw_size: Size


@dataclass(frozen=True, slots=True)
class Crop:
    """What one redraw is given, and what is needed to put its result back."""

    box: CropBox
    image: Image.Image
    mask: Image.Image
    blurred_mask: Image.Image


def select_boxes(
    boxes: Sequence[Box],
    scores: Sequence[float],
    image_size: Size,
    *,
    method: str = _BY_AREA,
    k: int = 0,
    min_ratio: float = 0.0,
    max_ratio: float = 1.0,
) -> list[int]:
    """Indices of the boxes that are kept, in the order they are redrawn."""

    if len(boxes) != len(scores):
        raise FacePassRegionError(f"{len(boxes)} boxes but {len(scores)} scores")
    if method not in (_BY_AREA, _BY_CONFIDENCE):
        raise FacePassRegionError(f"unknown mask filter method {method!r}")
    if k < 0:
        raise FacePassRegionError(f"mask k {k} is negative")
    picture = image_size[0] * image_size[1]
    areas = [(x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in boxes]
    kept = [i for i, area in enumerate(areas) if min_ratio <= area / picture <= max_ratio]
    if k == 0 or not kept:
        return kept
    ranked = areas if method == _BY_AREA else scores
    # NumPy's ascending sort, reversed, is what Forge's pass does; it also fixes the order of equal values.
    order = np.argsort([ranked[i] for i in kept])[-k:][::-1]
    return [kept[int(i)] for i in order]


def box_mask(box: Box, image_size: Size) -> Image.Image:
    """The filled box as a picture-sized mask. The pixel row and column at the far edges belong to it."""

    mask = Image.new("L", image_size, 0)
    ImageDraw.Draw(mask).rectangle(list(box), fill=255)
    return mask


def dilate_erode(mask: Image.Image, value: int) -> Image.Image:
    """Grow (positive) or shrink (negative) a mask with a square kernel ``abs(value)`` pixels wide."""

    if value == 0:
        return mask
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (abs(value), abs(value)))
    operation = cv2.dilate if value > 0 else cv2.erode
    return Image.fromarray(operation(np.array(mask), kernel, iterations=1))


def prepare_masks(masks: Sequence[Image.Image], *, grow: int, merge_mode: str) -> list[Image.Image]:
    """Grow or shrink every mask, drop the empty ones, and merge them when asked to."""

    if merge_mode not in (_MERGE_NONE, _MERGE):
        raise FacePassRegionError(f"mask mode {merge_mode!r} is not supported")
    prepared = [dilate_erode(mask, grow) for mask in masks]
    prepared = [mask for mask in prepared if mask.getbbox() is not None]
    if merge_mode == _MERGE and prepared:
        merged = np.bitwise_or.reduce(np.stack([np.array(mask) for mask in prepared]))
        return [Image.fromarray(merged)]
    return prepared


def redraw_size(box: Box, *, override: Size | None = None) -> Size:
    """The size the crop is redrawn at: ``override`` if the recipe sets one, else Forge's ``Strict`` size."""

    if override is not None:
        if any(side <= 0 or side % 8 for side in override):
            raise FacePassRegionError(f"redraw size {override} is not a positive multiple of 8")
        return override
    width, height = box[2] - box[0], box[3] - box[1]
    if width <= 0 or height <= 0:
        raise FacePassRegionError(f"box {box} has no area")
    aspect = width / height
    exact_width = math.sqrt(REDRAW_PIXELS * aspect)
    size = (
        round(exact_width / _REDRAW_STEP) * _REDRAW_STEP,
        round(exact_width / aspect / _REDRAW_STEP) * _REDRAW_STEP,
    )
    if 0 in size:
        raise FacePassRegionError(f"box {box} is too narrow to redraw")
    return size


def plan_regions(
    boxes: Sequence[Box],
    scores: Sequence[float],
    image_size: Size,
    args: Mapping[str, Any],
) -> list[Region]:
    """The redraws of one pass, from the detector's boxes and the pass's ``ad_*`` argument dictionary."""

    kept = [
        boxes[i]
        for i in select_boxes(
            boxes,
            scores,
            image_size,
            method=args.get("ad_mask_filter_method", _BY_AREA),
            k=int(args.get("ad_mask_k", 0)),
            min_ratio=float(args.get("ad_mask_min_ratio", 0.0)),
            max_ratio=float(args.get("ad_mask_max_ratio", 1.0)),
        )
    ]
    masks = prepare_masks(
        [box_mask(box, image_size) for box in kept],
        grow=int(args.get("ad_dilate_erode", 4)),
        merge_mode=args.get("ad_mask_merge_invert", _MERGE_NONE),
    )
    override = None
    if args.get("ad_use_inpaint_width_height", False):
        override = (int(args.get("ad_inpaint_width", 512)), int(args.get("ad_inpaint_height", 512)))
    # Mask j takes box j's shape even when a merge or an eroded-away mask has shifted the two apart, as on Forge.
    return [
        Region(mask=mask, redraw_size=redraw_size(box, override=override))
        for mask, box in zip(masks, kept, strict=False)
    ]


def blur_mask(mask: Image.Image, blur: int) -> Image.Image:
    """Gaussian blur with sigma ``blur`` and half-width ``int(2.5 * blur + 0.5)``."""

    if blur < 0:
        raise FacePassRegionError(f"mask blur {blur} is negative")
    if blur == 0:
        return mask
    side = 2 * int(2.5 * blur + 0.5) + 1
    return Image.fromarray(cv2.GaussianBlur(np.array(mask), (side, side), blur))


def _span(start: int, end: int, wanted: int, limit: int) -> tuple[int, int]:
    """Widen ``[start, end)`` evenly to ``wanted`` pixels, shifted inside ``[0, limit)`` and cut where it cannot fit."""

    extra = wanted - (end - start)
    start -= extra // 2
    end += extra - extra // 2
    if end >= limit:
        start, end = start - (end - limit), limit
    if start < 0:
        start, end = 0, end - start
    return start, min(end, limit)


def crop_box(mask: Image.Image, size: Size, *, padding: int) -> CropBox:
    """The mask's bounding box, padded and widened to the shape of ``size``, inside the picture."""

    bounds = mask.getbbox()
    if bounds is None:
        raise FacePassRegionError("the mask is empty")
    width, height = mask.size
    x0, y0 = max(bounds[0] - padding, 0), max(bounds[1] - padding, 0)
    x1, y1 = min(bounds[2] + padding, width), min(bounds[3] + padding, height)
    shape = size[0] / size[1]
    if (x1 - x0) / (y1 - y0) > shape:
        y0, y1 = _span(y0, y1, int((x1 - x0) / shape), height)
    else:
        x0, x1 = _span(x0, x1, int((y1 - y0) * shape), width)
    return x0, y0, x1, y1


def _resize_and_fill(image: Image.Image, size: Size) -> Image.Image:
    """Fit ``image`` inside ``size`` keeping its shape, and stretch its edge rows or columns over what is left."""

    width, height = size
    shape, source_shape = width / height, image.width / image.height
    inner_width = width if shape < source_shape else image.width * height // image.height
    inner_height = height if shape >= source_shape else image.height * width // image.width
    inner = image.resize((inner_width, inner_height), Image.Resampling.LANCZOS)
    left, top = width // 2 - inner_width // 2, height // 2 - inner_height // 2
    result = Image.new(image.mode, size)
    result.paste(inner, (left, top))
    if shape < source_shape and top > 0:
        result.paste(inner.resize((width, top), box=(0, 0, width, 0)), (0, 0))
        below = inner.resize((width, top), box=(0, inner_height, width, inner_height))
        result.paste(below, (0, top + inner_height))
    elif shape > source_shape and left > 0:
        result.paste(inner.resize((left, height), box=(0, 0, 0, height)), (0, 0))
        beside = inner.resize((left, height), box=(inner_width, 0, inner_width, height))
        result.paste(beside, (left + inner_width, 0))
    return result


def _resize_and_crop(image: Image.Image, size: Size) -> Image.Image:
    """Cover ``size`` keeping the shape of ``image``, and cut off what sticks out equally on both sides."""

    width, height = size
    shape, source_shape = width / height, image.width / image.height
    inner_width = width if shape > source_shape else image.width * height // image.height
    inner_height = height if shape <= source_shape else image.height * width // image.width
    inner = image.resize((inner_width, inner_height), Image.Resampling.LANCZOS)
    result = Image.new(image.mode, size)
    result.paste(inner, (width // 2 - inner_width // 2, height // 2 - inner_height // 2))
    return result


def cut_crop(image: Image.Image, region: Region, *, blur: int, padding: int) -> Crop:
    """Blur the region's mask and cut the picture and mask around it, both at the redraw size."""

    if image.size != region.mask.size:
        raise FacePassRegionError(f"the mask is {region.mask.size}, the picture {image.size}")
    blurred = blur_mask(region.mask, blur)
    box = crop_box(blurred, region.redraw_size, padding=padding)
    return Crop(
        box=box,
        image=_resize_and_fill(image.convert("RGB").crop(box), region.redraw_size),
        mask=_resize_and_fill(blurred.crop(box), region.redraw_size),
        blurred_mask=blurred,
    )


def paste_back(image: Image.Image, redrawn: Image.Image, crop: Crop) -> Image.Image:
    """``image`` with the redrawn crop blended in through the blurred mask; other pixels stay as they were."""

    if redrawn.size != crop.image.size:
        raise FacePassRegionError(f"the redraw is {redrawn.size}, not {crop.image.size}")
    x0, y0, x1, y1 = crop.box
    under = Image.new("RGBA", image.size)
    under.paste(_resize_and_crop(redrawn.convert("RGB"), (x1 - x0, y1 - y0)), (x0, y0))
    original = image.convert("RGB")
    # The original, made transparent where the mask is, goes on top. Premultiplied, to round as Forge does.
    over = Image.new("RGBa", image.size)
    over.paste(original.convert("RGBA").convert("RGBa"), mask=ImageOps.invert(crop.blurred_mask))
    under.alpha_composite(over.convert("RGBA"))
    return under.convert("RGB")
