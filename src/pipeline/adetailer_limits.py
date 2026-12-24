"""The ADetailer card's number settings: range, step and reference values. The card and the help pages read them here."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AdetailerNumber:
    key: str
    label: str
    low: float
    high: float
    step: float
    #: What a new card starts with, for the face pass and for the hand pass.
    face: float
    hands: float


#: In the order the card shows them. A whole number stays an ``int``: the card makes a whole-number field of it.
ADETAILER_NUMBERS: tuple[AdetailerNumber, ...] = (
    AdetailerNumber("confidence", "Confidence", 0.0, 1.0, 0.01, face=0.35, hands=0.30),
    AdetailerNumber("steps", "Steps", 1, 150, 1, face=14, hands=12),
    AdetailerNumber("cfg", "CFG", 1.0, 24.0, 0.1, face=5.5, hands=5.0),
    AdetailerNumber("denoising", "Denoising", 0.0, 1.0, 0.01, face=0.32, hands=0.25),
    AdetailerNumber("padding", "Padding", 0, 256, 1, face=32, hands=16),
    AdetailerNumber("mask_blur", "Mask Blur", 0, 64, 1, face=6, hands=4),
    AdetailerNumber("dilate_erode", "Dilate / Erode", -64, 64, 1, face=4, hands=6),
    AdetailerNumber("mask_max_k", "Retained Masks (Top-K)", 0, 16, 1, face=3, hands=6),
    AdetailerNumber("mask_min_ratio", "Mask Min Ratio", 0.0, 1.0, 0.001, face=0.0, hands=0.003),
    AdetailerNumber("mask_max_ratio", "Mask Max Ratio", 0.0, 1.0, 0.001, face=1.0, hands=1.0),
    AdetailerNumber("inpaint_width", "Inpaint Width", 64, 4096, 64, face=1024, hands=1024),
    AdetailerNumber("inpaint_height", "Inpaint Height", 64, 4096, 64, face=1024, hands=1024),
)
ADETAILER_NUMBER: dict[str, AdetailerNumber] = {row.key: row for row in ADETAILER_NUMBERS}
