"""Checks of a masked inpaint, an outpaint and a ControlNet picture, from the finished file (MATRIX-M6).

* Masked inpaint: outside the mask the picture is the source, within a stated tolerance.  The mask's edge is blended over
  its blur, so a margin around the mask is not judged.  The numbers are ``MASK_TOLERANCE``, provisional until a real
  picture is measured; every result of the check says so.
* Outpaint: the picture has the planned size, and the original lies in it unchanged (the app pastes it back exactly).
* ControlNet: the unit that was sent is in the record the app saved.  The picture's own metadata is read first; when it
  names no unit, the manifest the same save writes beside the picture (``manifests/<name>.json``) is accepted.  The result
  says which of the two was read: a manifest is a record about the picture, never proof from the picture.
"""

from __future__ import annotations

import io
import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageFilter

from tools.matrix.checks import media, metadata
from tools.matrix.checks.base import CheckResult, Context, fail, ok


@dataclass(frozen=True)
class MaskTolerance:
    """The one place for the numbers of ``outside_mask_unchanged``."""

    #: A channel value may differ this much from the source (of 255) ...
    pixel: int = 8
    #: ... in all but this share of the judged pixels.
    outlier_share: float = 0.001
    #: Inside the mask at least this share must differ by more than ``pixel``, or the edit did nothing.
    min_changed_share: float = 0.01
    #: Pixels around the mask that are not judged: ``margin_per_blur * blur + margin_base``.
    margin_per_blur: int = 3
    margin_base: int = 8
    #: Added to every result until the numbers rest on a measured real picture.
    note: str = "provisional tolerance, not yet measured on a real picture"


MASK_TOLERANCE = MaskTolerance()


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
    limits = MASK_TOLERANCE
    margin = limits.margin_per_blur * int(ctx.get("mask_blur", 0)) + limits.margin_base
    outside = _off_share(picture, source, ImageChops.invert(_grown(mask, margin)), limits.pixel)
    if outside > limits.outlier_share:
        return fail(
            name,
            f"{outside:.2%} of the pixels outside the mask changed by more than {limits.pixel}/255 "
            f"(at most {limits.outlier_share:.1%}; {limits.note})",
        )
    inside = _off_share(picture, source, mask, limits.pixel)
    if inside < limits.min_changed_share:
        return fail(name, f"nothing changed inside the mask ({limits.note})")
    return ok(
        name,
        f"outside the mask (margin {margin} px) {outside:.3%} of the pixels differ by more than "
        f"{limits.pixel}/255; inside {inside:.0%} do ({limits.note})",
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


def _units_in(record: Any) -> list[Any]:
    units = record.get("units") if isinstance(record, Mapping) else None
    return list(units) if isinstance(units, list) else []


def _recorded_units(output: Path, ctx: Context) -> tuple[list[Any], str, str]:
    """``(units, where they were read, problem)``: the picture's own metadata first, then the manifest beside it."""

    payload, unreadable = metadata.load_payload(output, ctx)
    if payload is None:
        return [], "", unreadable
    for holder in (payload, payload.get("stage_manifest")):
        units = _units_in(holder.get("controlnet_units") if isinstance(holder, Mapping) else None)
        if units:
            return units, "the picture's own metadata", ""
    manifest, problem = _manifest_of(output)
    if manifest is None:
        return [], "", f"the picture's metadata names no ControlNet unit and {problem}"
    units = _units_in(manifest.get("controlnet_units"))
    if not units:
        return [], "", "no ControlNet unit is recorded in the picture or in the manifest beside it"
    return units, "the manifest beside the picture (the picture itself names no unit)", ""


def controlnet_recorded(output: Any, intent: Mapping[str, Any], ctx: Context) -> CheckResult:
    name = "controlnet_recorded"
    problem = media.file_problem(output)
    if problem:
        return fail(name, problem)
    wanted = ctx.get("controlnet")
    if not wanted:
        return fail(name, "no ControlNet unit to compare with")
    units, where, problem = _recorded_units(Path(str(output)), ctx)
    if problem:
        return fail(name, problem)
    if len(units) != 1:
        return fail(name, f"{len(units)} ControlNet units are recorded in {where}, expected 1")
    unit = units[0]
    if not isinstance(unit, Mapping):
        return fail(name, f"the ControlNet unit in {where} is not a record")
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
        return fail(name, f"read from {where}: " + "; ".join(problems))
    return ok(
        name, f"{unit['modality']} unit {unit['unit_model']} at {unit['weight']}, read from {where}"
    )
