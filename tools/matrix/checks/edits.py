"""Checks of a masked inpaint, an outpaint and a ControlNet picture, from the finished file (MATRIX-M6).

* Masked inpaint: outside the mask the picture is the source, within a stated tolerance.  The mask's edge is blended over
  its blur, so a margin of ``3 * blur + 8`` pixels around the mask is not judged.
* Outpaint: the picture has the planned size, and the original lies in it unchanged (the app pastes it back exactly).
* ControlNet: the unit that was sent is in the record the app saved with the picture.  A PNG's own metadata does not hold
  it; the manifest the same save writes beside the picture (``manifests/<name>.json``) does.
"""

from __future__ import annotations

import io
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageFilter

from tools.matrix.checks import media
from tools.matrix.checks.base import CheckResult, Context, fail, ok

#: A channel value may differ this much from the source (of 255), in all but this share of the judged pixels.
PIXEL_TOLERANCE = 8
OUTLIER_SHARE = 0.001
#: Inside the mask at least this share must differ by more than the tolerance, or the edit did nothing.
MIN_CHANGED_SHARE = 0.01


def _rgb(data: Any) -> Image.Image:
    source = io.BytesIO(data) if isinstance(data, bytes) else Path(str(data))
    with Image.open(source) as image:
        return image.convert("RGB")


def _off_share(a: Image.Image, b: Image.Image, where: Image.Image, tolerance: int) -> float:
    """The share of the pixels in ``where`` (white) whose worst channel differs by more than ``tolerance``."""

    red, green, blue = ImageChops.difference(a, b).split()
    worst = ImageChops.lighter(ImageChops.lighter(red, green), blue).histogram(where)
    total = sum(worst)
    if not total:
        raise ValueError("no pixels to compare")
    return sum(worst[tolerance + 1 :]) / total


def _grown(mask: Image.Image, margin: int) -> Image.Image:
    for _ in range((margin + 1) // 2):
        mask = mask.filter(ImageFilter.MaxFilter(5))
    return mask


def outside_mask_unchanged(output: Any, intent: Mapping[str, Any], ctx: Context) -> CheckResult:
    name = "outside_mask_unchanged"
    problem = media.file_problem(output)
    if problem:
        return fail(name, problem)
    if "source_png" not in ctx or "mask_png" not in ctx:
        return fail(name, "no source and mask to compare with, or they no longer match the plan")
    picture, source = _rgb(output), _rgb(ctx["source_png"])
    if picture.size != source.size:
        return fail(name, f"picture is {picture.size}, the source is {source.size}")
    with Image.open(io.BytesIO(ctx["mask_png"])) as opened:
        mask = opened.convert("L").point(lambda value: 255 if value else 0)
    if mask.size != source.size:
        return fail(name, f"mask is {mask.size}, the source is {source.size}")
    margin = 3 * int(ctx.get("mask_blur", 0)) + 8
    outside = _off_share(picture, source, ImageChops.invert(_grown(mask, margin)), PIXEL_TOLERANCE)
    if outside > OUTLIER_SHARE:
        return fail(
            name,
            f"{outside:.2%} of the pixels outside the mask changed by more than {PIXEL_TOLERANCE}/255 "
            f"(at most {OUTLIER_SHARE:.1%})",
        )
    inside = _off_share(picture, source, mask, PIXEL_TOLERANCE)
    if inside < MIN_CHANGED_SHARE:
        return fail(name, "nothing changed inside the mask")
    return ok(
        name,
        f"outside the mask (margin {margin} px) {outside:.3%} of the pixels differ by more than "
        f"{PIXEL_TOLERANCE}/255; inside {inside:.0%} do",
    )


def outpaint_size(output: Any, intent: Mapping[str, Any], ctx: Context) -> CheckResult:
    name = "outpaint_size"
    problem = media.file_problem(output)
    if problem:
        return fail(name, problem)
    if not {"source_png", "size", "offset"} <= set(ctx):
        return fail(name, "no source and size to compare with, or they no longer match the plan")
    picture, source = _rgb(output), _rgb(ctx["source_png"])
    if picture.size != tuple(ctx["size"]):
        return fail(name, f"picture is {picture.size}, expected {tuple(ctx['size'])}")
    left, top = ctx["offset"]
    kept = picture.crop((left, top, left + source.width, top + source.height))
    if kept.tobytes() != source.tobytes():
        return fail(name, "the original picture is not unchanged inside the outpaint")
    return ok(name, f"{picture.width} x {picture.height}, with the original unchanged inside")


def _manifest_of(output: Path) -> tuple[dict[str, Any] | None, str]:
    path = output.parent / "manifests" / f"{output.stem}.json"
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"the picture's manifest cannot be read: {type(exc).__name__}"
    if not isinstance(manifest, dict):
        return None, "the picture's manifest is not a record"
    named = Path(str(manifest.get("path") or "")).name
    if named != output.name:
        return None, f"the manifest names another picture: {named or 'none'}"
    return manifest, ""


def controlnet_recorded(output: Any, intent: Mapping[str, Any], ctx: Context) -> CheckResult:
    name = "controlnet_recorded"
    problem = media.file_problem(output)
    if problem:
        return fail(name, problem)
    wanted = ctx.get("controlnet")
    if not wanted:
        return fail(name, "no ControlNet unit to compare with")
    manifest, problem = _manifest_of(Path(str(output)))
    if manifest is None:
        return fail(name, problem)
    record = manifest.get("controlnet_units")
    units = record.get("units") if isinstance(record, dict) else None
    if not units:
        return fail(name, "no ControlNet unit is recorded with the picture")
    if len(units) != 1:
        return fail(name, f"{len(units)} ControlNet units are recorded, expected 1")
    unit = units[0]
    # ``unit_model`` and the sent hash are only written when the request is sent, never by planning.
    problems = [
        f"{what} is {got!r}, expected {want!r}"
        for what, got, want in (
            ("modality", unit.get("modality"), wanted["modality"]),
            ("model", str(unit.get("model") or "").lower(), str(wanted["model"]).lower()),
            ("weight", unit.get("weight"), wanted["weight"]),
            ("map", unit.get("image_sha256_sent"), wanted["map_sha256"]),
        )
        if got != want
    ]
    if not unit.get("unit_model"):
        problems.append("no model name sent to Forge is recorded")
    if problems:
        return fail(name, "; ".join(problems))
    return ok(name, f"{unit['modality']} unit {unit['unit_model']} at {unit['weight']} was sent")
