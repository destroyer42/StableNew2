"""VIDEO-07A: lay out MAGREF reference pictures on one canvas, with a matching mask, before upload.

MAGREF (a Wan 2.1 I2V-14B fine-tune) takes several reference pictures of the subjects to keep.  On the standard I2V path
the workflow accepts one start image, so StableNew pastes the references onto a single neutral canvas of the job's target
size and records where each went.  The canvas is what gets uploaded as ``source_image``; the mask (white where a
reference sits) is written beside it for the record and for the later identity screen (VIDEO-07B).  Stock ComfyUI nodes
do not read the mask.

The layout step is plain arithmetic (no imaging library); only ``render_reference_canvas`` needs Pillow.  NOT QUALIFIED:
nothing here has run with the real weights, so whether this collage steers MAGREF is unmeasured.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MAX_REFERENCES = 4
#: Neutral mid grey, the colour ComfyUI uses for an empty conditioning frame.
BACKGROUND_RGB = (127, 127, 127)
#: Gap between cells and around the edge, as a fraction of the shorter canvas side.
GUTTER_FRACTION = 0.02


class ReferenceCanvasError(ValueError):
    """A reference list or canvas size the composer cannot lay out."""


@dataclass(frozen=True)
class PlacedReference:
    """Where one reference lands: its fitted size and top-left corner on the canvas."""

    index: int
    x: int
    y: int
    width: int
    height: int


@dataclass(frozen=True)
class CanvasLayout:
    canvas_width: int
    canvas_height: int
    placements: tuple[PlacedReference, ...]

    def as_record(self) -> dict[str, Any]:
        return {
            "canvas": {"width": self.canvas_width, "height": self.canvas_height},
            "references": [
                {"index": p.index, "x": p.x, "y": p.y, "width": p.width, "height": p.height}
                for p in self.placements
            ],
        }


def _grid_shape(count: int, canvas_width: int, canvas_height: int) -> tuple[int, ...]:
    """Cells per row (landscape) or per column (portrait), in order."""

    if count == 1:
        return (1,)
    if count == 2:
        return (1, 1)
    return (2,) * (count // 2) + ((1,) if count % 2 else ())


def _cells(count: int, canvas_width: int, canvas_height: int) -> list[tuple[int, int, int, int]]:
    """Cell rectangles (x, y, width, height), in reference order, inside the gutter."""

    gutter = max(1, round(min(canvas_width, canvas_height) * GUTTER_FRACTION))
    inner_w = canvas_width - 2 * gutter
    inner_h = canvas_height - 2 * gutter
    landscape = canvas_width >= canvas_height
    if count == 2:
        # Two cells along the longer side.
        shape: tuple[int, ...] = (1, 1)
    elif count <= 1:
        shape = (1,)
    else:
        shape = _grid_shape(count, canvas_width, canvas_height)
    if count <= 2:
        lines = len(shape)
        if landscape:
            cell_w = (inner_w - gutter * (lines - 1)) // lines
            return [(gutter + i * (cell_w + gutter), gutter, cell_w, inner_h) for i in range(lines)]
        cell_h = (inner_h - gutter * (lines - 1)) // lines
        return [(gutter, gutter + i * (cell_h + gutter), inner_w, cell_h) for i in range(lines)]
    # 3 or 4 references: two rows (landscape) or two columns (portrait) of up to two cells; an odd last
    # line holds one cell centred across the full width of that line.
    rows = len(shape)
    cell_h = (inner_h - gutter * (rows - 1)) // rows
    cell_w = (inner_w - gutter) // 2
    cells: list[tuple[int, int, int, int]] = []
    for row, per_row in enumerate(shape):
        y = gutter + row * (cell_h + gutter)
        if per_row == 2:
            cells.append((gutter, y, cell_w, cell_h))
            cells.append((gutter + cell_w + gutter, y, cell_w, cell_h))
        else:
            cells.append((gutter + (inner_w - cell_w) // 2, y, cell_w, cell_h))
    return cells


def plan_reference_canvas(
    canvas_size: tuple[int, int],
    reference_sizes: Sequence[tuple[int, int]],
) -> CanvasLayout:
    """Fit each reference inside its cell, keeping its aspect ratio, centred in the cell.

    ``canvas_size`` and every entry of ``reference_sizes`` are (width, height) in pixels.  Pictures are scaled to
    fit (never cropped), up or down.  One to ``MAX_REFERENCES`` references are accepted.
    """

    canvas_width, canvas_height = canvas_size
    if canvas_width < 64 or canvas_height < 64:
        raise ReferenceCanvasError("canvas must be at least 64x64")
    count = len(reference_sizes)
    if not 1 <= count <= MAX_REFERENCES:
        raise ReferenceCanvasError(f"give 1 to {MAX_REFERENCES} reference pictures, got {count}")
    for index, (width, height) in enumerate(reference_sizes):
        if width < 1 or height < 1:
            raise ReferenceCanvasError(f"reference {index + 1} has no size")
    placements = []
    for index, ((cx, cy, cw, ch), (rw, rh)) in enumerate(
        zip(_cells(count, canvas_width, canvas_height), reference_sizes, strict=True)
    ):
        scale = min(cw / rw, ch / rh)
        width = max(1, min(cw, round(rw * scale)))
        height = max(1, min(ch, round(rh * scale)))
        placements.append(
            PlacedReference(
                index=index,
                x=cx + (cw - width) // 2,
                y=cy + (ch - height) // 2,
                width=width,
                height=height,
            )
        )
    return CanvasLayout(canvas_width, canvas_height, tuple(placements))


def render_reference_canvas(layout: CanvasLayout, images: Sequence[Any]) -> tuple[Any, Any]:
    """Paste the pictures per ``layout``; return (canvas RGB, mask L) Pillow images.

    ``images`` are Pillow images in the order the layout was planned for.  The mask is 255 on each pasted
    reference and 0 elsewhere.
    """

    from PIL import Image  # local import: planning needs no imaging library

    if len(images) != len(layout.placements):
        raise ReferenceCanvasError("image count does not match the layout")
    canvas = Image.new("RGB", (layout.canvas_width, layout.canvas_height), BACKGROUND_RGB)
    mask = Image.new("L", (layout.canvas_width, layout.canvas_height), 0)
    for placement, image in zip(layout.placements, images, strict=True):
        fitted = image.convert("RGB").resize((placement.width, placement.height), Image.LANCZOS)
        canvas.paste(fitted, (placement.x, placement.y))
        mask.paste(
            255,
            (
                placement.x,
                placement.y,
                placement.x + placement.width,
                placement.y + placement.height,
            ),
        )
    return canvas, mask


def write_reference_canvas(
    layout: CanvasLayout, images: Sequence[Any], out_dir: Path, stem: str = "magref_canvas"
) -> dict[str, Path]:
    """Write ``<stem>.png`` (upload this) and ``<stem>_mask.png`` into ``out_dir``."""

    canvas, mask = render_reference_canvas(layout, images)
    out_dir.mkdir(parents=True, exist_ok=True)
    canvas_path = out_dir / f"{stem}.png"
    mask_path = out_dir / f"{stem}_mask.png"
    canvas.save(canvas_path)
    mask.save(mask_path)
    return {"canvas": canvas_path, "mask": mask_path}


__all__ = [
    "BACKGROUND_RGB",
    "MAX_REFERENCES",
    "CanvasLayout",
    "PlacedReference",
    "ReferenceCanvasError",
    "plan_reference_canvas",
    "render_reference_canvas",
    "write_reference_canvas",
]
