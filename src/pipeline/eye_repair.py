"""EYE-REPAIR-PASS: the "Repair eyes" pass, its settings and its sums (pure over PIL pictures; no engine call).

It is a third pass of the face pass stage, off unless switched on, for SDXL checkpoints on ComfyUI. The recipe was rated
on 25 December 2026 (5 of 6 repaired, none worse) and is kept as it was: enlarge a square around the whole face, redraw
only the eyes with a short eye prompt, and paste only the eyes back. ``comfy_face_pass`` runs it with the face pass's own
loop, paste and proof; this module only says where the eyes are and which square is enlarged.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from PIL import Image

if TYPE_CHECKING:
    from src.pipeline.face_pass_regions import Box, Crop, CropBox, Region, Size

LABEL: Final = "eyes"
SWITCH_LABEL: Final = "Repair eyes"
KEY: Final = "enable_eye_pass"
PROMPT_KEY: Final = "adetailer_eyes_prompt"
NEGATIVE_KEY: Final = "adetailer_eyes_negative_prompt"
STRENGTH_KEY: Final = "adetailer_eyes_denoise"
STEPS_KEY: Final = "adetailer_eyes_steps"
CFG_KEY: Final = "adetailer_eyes_cfg"
SAMPLER_KEY: Final = "adetailer_eyes_sampler"

#: The rated words said "of an adult aged {age}". The app does not know the age, so it is left out.
DEFAULT_PROMPT: Final = "close photo of the eyes of an adult, round pupils, both eyes looking the same way, natural skin, sharp"
DEFAULT_NEGATIVE: Final = "deformed eyes, crossed eyes, glasses, blurry, drawing"
DEFAULT_STRENGTH: Final = 0.5
MIN_STRENGTH: Final = 0.05
DEFAULT_STEPS: Final = 14
DEFAULT_CFG: Final = 5.5
DEFAULT_SAMPLER: Final = "DPM++ 2M Karras"

#: The name the evidence gives the detector (YuNet's eye points, ``src/review/face_quality.py``).
DETECTOR: Final = "yunet_eyes"
#: The enlarged square, and the size the eyes are redrawn at.
REDRAW_SIDE: Final = 1024
MIN_FACE_PX: Final = 40
#: Eyes closer together than this share of the face's width: a side view, which was not tested.
SIDE_VIEW_SHARE: Final = 0.25
_MIN_CUT = 128
_GROW_PX = 4
_SMALL_CUT = 400
_BLUR_SMALL, _BLUR = 3, 6

NOT_COMFY: Final = (
    f"{SWITCH_LABEL} runs only on ComfyUI. Set the picture engine to ComfyUI or Automatic, or switch "
    f"{SWITCH_LABEL} off"
)
NOT_SDXL: Final = f"{SWITCH_LABEL} works only with SDXL checkpoints"

#: The face pass stage with only the eye repair in it.
ALONE: Final[Mapping[str, bool]] = {
    "enable_face_pass": False,
    "enable_hands_pass": False,
    "ad_hands_enabled": False,
}

TOO_SMALL: Final = f"the face is under {MIN_FACE_PX} pixels wide"
SIDE_VIEW: Final = "a side view: the eyes are too close together"


def eye_repair_on(section: Any) -> bool:
    """Whether a face pass section asks for the eye repair. A section without the key does not."""

    return isinstance(section, Mapping) and bool(section.get(KEY))


def record_section(record: Any) -> Mapping[str, Any]:
    """The settings of a compiled job's enabled face pass stage; empty without one."""

    from src.image_backends.comfy_sdxl_img2img import ADETAILER, stage_settings

    for stage in getattr(record, "stage_chain", None) or ():
        if stage.enabled and stage.stage_type == ADETAILER:
            return stage_settings(stage.to_dict())
    return {}


def wants_eye_repair(record: Any) -> bool:
    """Whether a compiled job has an enabled face pass stage with the eye repair on."""

    return eye_repair_on(record_section(record))


def runs_alone(section: Mapping[str, Any]) -> bool:
    """Whether a face pass section runs the eye repair and neither the face nor the hands."""

    hands = section.get("enable_hands_pass", section.get("ad_hands_enabled", False))
    return eye_repair_on(section) and not (section.get("enable_face_pass", True) or hands)


def eye_arguments(config: Mapping[str, Any]) -> dict[str, Any]:
    """The pass in the face pass's own argument names. A blank text takes the standard words."""

    sampler = str(config.get(SAMPLER_KEY) or DEFAULT_SAMPLER)
    strength, steps, cfg = (
        default if config.get(key) is None else config[key]
        for key, default in (
            (STRENGTH_KEY, DEFAULT_STRENGTH),
            (STEPS_KEY, DEFAULT_STEPS),
            (CFG_KEY, DEFAULT_CFG),
        )
    )
    return {
        "ad_model": DETECTOR,
        "ad_tab_enable": eye_repair_on(config),
        "ad_prompt": str(config.get(PROMPT_KEY) or "").strip() or DEFAULT_PROMPT,
        "ad_negative_prompt": str(config.get(NEGATIVE_KEY) or "").strip() or DEFAULT_NEGATIVE,
        "ad_mask_blur": _BLUR,
        "ad_inpaint_only_masked": True,
        "ad_use_steps": True,
        "ad_steps": steps,
        "ad_use_cfg_scale": True,
        "ad_cfg_scale": cfg,
        "ad_denoising_strength": strength,
        "ad_use_sampler": True,
        "ad_sampler": sampler,
        "ad_scheduler": "Karras" if sampler.endswith(" Karras") else "Use same scheduler",
    }


# -- the sums ----------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FaceEyes:
    """One face as YuNet reports it: its box (left, top, width, height), score and the two eye points."""

    box: tuple[float, float, float, float]
    score: float
    eyes: tuple[tuple[float, float], tuple[float, float]]

    @property
    def centre(self) -> tuple[float, float]:
        (ax, ay), (bx, by) = self.eyes
        return (ax + bx) / 2, (ay + by) / 2

    @property
    def across(self) -> float:
        return abs(self.eyes[0][0] - self.eyes[1][0])

    @property
    def refusal(self) -> str | None:
        """Why this face is left alone, or ``None``."""

        if self.box[2] < MIN_FACE_PX:
            return TOO_SMALL
        if self.across < SIDE_VIEW_SHARE * self.box[2]:
            return SIDE_VIEW
        return None


#: Finds the faces of a picture, the largest first.
FindFaces = Callable[[Image.Image], Sequence[FaceEyes]]


def eye_box(face: FaceEyes) -> Box:
    x, y = face.centre
    d = max(face.across, SIDE_VIEW_SHARE * face.box[2])
    return x - d, y - 0.45 * d, x + d, y + 0.45 * d


def _centre(box: Box) -> tuple[float, float]:
    return (box[0] + box[2]) / 2, (box[1] + box[3]) / 2


def square_cut(box: Box, picture: Size) -> CropBox:
    """The square around the whole face that is enlarged, inside the picture."""

    width = box[2] - box[0]
    x, y = _centre(box)
    y += 0.35 * width
    side = min(max(round(2.2 * width), _MIN_CUT), *picture)
    left, top = (
        min(max(round(middle - side / 2), 0), limit - side)
        for middle, limit in ((x, picture[0]), (y, picture[1]))
    )
    return left, top, left + side, top + side


def second_look(first: Box, cut: CropBox, faces: Sequence[FaceEyes]) -> tuple[Box, bool]:
    """The eye box found on the enlarged square, in the picture's own pixels, and whether it replaced ``first``."""

    scale = (cut[2] - cut[0]) / REDRAW_SIDE
    x, y = _centre(first)
    found = []
    for face in faces:
        left, top, right, bottom = (value * scale for value in eye_box(face))
        box = (cut[0] + left, cut[1] + top, cut[0] + right, cut[1] + bottom)
        there = _centre(box)
        found.append((math.hypot(there[0] - x, there[1] - y), box))
    if not found:
        return first, False
    distance, box = min(found)
    return (box, True) if distance <= first[2] - first[0] else (first, False)


def cut_eyes(
    picture: Image.Image,
    face: FaceEyes,
    *,
    enlarge: Callable[[Image.Image], Image.Image],
    find: FindFaces,
) -> tuple[Region, Crop, dict[str, Any]]:
    """The redraw of one face's eyes, for ``run_passes``: its mask, the enlarged square, and what is recorded."""

    # Here and not above: the settings are read where OpenCV must not be needed.
    from src.pipeline.face_pass_regions import Crop, Region, blur_mask, box_mask

    first = eye_box(face)
    cut = square_cut(first, picture.size)
    large = enlarge(picture.convert("RGB").crop(cut))
    box, moved = second_look(first, cut, find(large))
    grown = (
        round(box[0]) - _GROW_PX,
        round(box[1]) - _GROW_PX,
        round(box[2]) + _GROW_PX,
        round(box[3]) + _GROW_PX,
    )
    # Nothing outside the enlarged square was redrawn, so the mask ends there too.
    inside = Image.new("L", picture.size, 0)
    inside.paste(box_mask(grown, picture.size).crop(cut), cut[:2])
    side = cut[2] - cut[0]
    blur = _BLUR_SMALL if side < _SMALL_CUT else _BLUR
    size = (REDRAW_SIDE, REDRAW_SIDE)
    crop = Crop(
        box=cut,
        image=large,
        mask=inside.crop(cut).resize(size, Image.Resampling.NEAREST),
        blurred_mask=blur_mask(inside, blur),
    )
    record = {"eye_box": list(grown), "found_again": moved, "mask_blur": blur}
    return Region(mask=inside, redraw_size=size), crop, record


def faces_record(faces: Sequence[FaceEyes]) -> list[dict[str, Any]]:
    """Every face looked at, in the face pass's record form."""

    return [
        {
            "box": [
                round(value, 2)
                for value in (
                    face.box[0],
                    face.box[1],
                    face.box[0] + face.box[2],
                    face.box[1] + face.box[3],
                )
            ],
            "score": round(face.score, 4),
            "kept": face.refusal is None,
            "reason": face.refusal,
        }
        for face in faces
    ]


def result_note(boxes: Sequence[Mapping[str, Any]]) -> str:
    """What the result says about faces whose eyes were left alone; empty when every face was repaired."""

    if not boxes:
        return "no eyes found, so no eyes were changed"
    reasons = list(dict.fromkeys(str(item["reason"]) for item in boxes if not item["kept"]))
    if not reasons:
        return ""
    left = sum(not item["kept"] for item in boxes)
    return f"eyes left as they were on {left} of {len(boxes)} faces ({'; '.join(reasons)})"


__all__ = [
    "ALONE",
    "DEFAULT_NEGATIVE",
    "DEFAULT_PROMPT",
    "DEFAULT_STRENGTH",
    "DETECTOR",
    "KEY",
    "LABEL",
    "MIN_STRENGTH",
    "NEGATIVE_KEY",
    "NOT_COMFY",
    "NOT_SDXL",
    "PROMPT_KEY",
    "REDRAW_SIDE",
    "STRENGTH_KEY",
    "SWITCH_LABEL",
    "FaceEyes",
    "cut_eyes",
    "eye_arguments",
    "eye_box",
    "eye_repair_on",
    "faces_record",
    "record_section",
    "result_note",
    "runs_alone",
    "second_look",
    "square_cut",
    "wants_eye_repair",
]
