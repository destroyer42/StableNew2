"""The contact sheet: each scored face with its score, bucket, yaw and flags under it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from tools.qualification.ident_score.score import CROP_PX

COLUMNS = 6
_CAPTION_PX = 44
_PAD = 6


def caption(item: Mapping[str, Any]) -> str:
    label = f"frame {item['frame']}" if "frame" in item else Path(item["name"]).name[:34]
    if item["score"] is None:
        return f"{label}\nNO FACE"
    yaw = "?" if item["yaw"] is None else f"{item['yaw']:.0f}"
    extra = f"  {item['faces']} FACES" if item["faces"] > 1 else ""
    return f"{label}\n{item['score']:.3f}  {item['bucket'] or 'no bucket'}  yaw {yaw}{extra}"


def write_sheet(
    path: Path, items: Sequence[Mapping[str, Any]], crops: Sequence[Image.Image]
) -> None:
    cell_w, cell_h = CROP_PX + 2 * _PAD, CROP_PX + _CAPTION_PX + 2 * _PAD
    columns = max(1, min(COLUMNS, len(items)))
    rows = max(1, -(-len(items) // columns))
    sheet = Image.new("RGB", (columns * cell_w, rows * cell_h), (24, 24, 24))
    draw = ImageDraw.Draw(sheet)
    for index, (item, crop) in enumerate(zip(items, crops, strict=True)):
        x, y = (index % columns) * cell_w + _PAD, (index // columns) * cell_h + _PAD
        sheet.paste(crop, (x + (CROP_PX - crop.width) // 2, y + (CROP_PX - crop.height) // 2))
        draw.multiline_text((x, y + CROP_PX + 4), caption(item), fill=(235, 235, 235), spacing=4)
    sheet.save(path)
