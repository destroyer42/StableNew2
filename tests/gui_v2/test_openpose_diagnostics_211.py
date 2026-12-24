"""Pure operator diagnostics for pose models, geometry and input images."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from src.conditioning.openpose_diagnostics import (
    geometry_feedback,
    input_image_facts,
    pose_model_hint,
)


@pytest.mark.parametrize(
    "model,status",
    [
        ("diffusers_xl_depth_full [12345678]", "incompatible"),
        ("ttplanetSDXLControlnet_v20Fp16", "incompatible"),
        ("thibaud_xl_openpose", "unverified"),
        ("custom_model", "unverified"),
        ("depth_in_an_arbitrary_name", "unverified"),
    ],
)
def test_family_evidence_is_never_reported_as_pose_qualification(model, status) -> None:
    assert pose_model_hint(model).status == status


@pytest.mark.parametrize(
    "mode,fragment",
    [
        ("Just Resize", "stretches"),
        ("Crop and Resize", "crops"),
        ("Resize and Fill", "pads"),
    ],
)
def test_geometry_feedback_is_specific_and_flags_aspect_ratio_mismatch(mode, fragment) -> None:
    text = geometry_feedback(1024, 1024, mode, target=(512, 1024))
    assert fragment in text and "Aspect ratios differ" in text and "512x1024" in text


def test_palette_transparency_and_opaque_rgba_are_distinguished_without_rewriting_bytes() -> None:
    for mode, alpha, expected in [("RGBA", 255, False), ("RGBA", 0, True)]:
        image = Image.new(mode, (64, 96), (0, 0, 0, alpha))
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        data = buffer.getvalue()
        facts = input_image_facts(data)
        assert facts["has_transparency"] is expected and facts["width"] == 64
    palette = Image.new("P", (64, 96), 0)
    palette_buffer = io.BytesIO()
    palette.save(palette_buffer, format="PNG", transparency=0)
    assert input_image_facts(palette_buffer.getvalue())["has_transparency"] is True
