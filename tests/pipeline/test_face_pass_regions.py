"""COMFY-FACEPASS build row 2: the regions a face or hand pass redraws. Every expected number is worked out by hand."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageChops

from src.pipeline import face_pass_regions as regions
from src.pipeline.adetailer_localized import blend_margin

# Areas 100, 400 and 225 of a 10 000 pixel picture; the smallest box scores highest.
BOXES = [(0, 0, 10, 10), (20, 20, 40, 40), (50, 50, 65, 65)]
SCORES = [0.9, 0.5, 0.7]


@pytest.mark.parametrize(
    ("settings", "kept"),
    [
        ({}, [0, 1, 2]),  # k = 0 keeps the detector's order
        ({"k": 2}, [1, 2]),
        ({"k": 2, "method": "Confidence"}, [0, 2]),
        ({"k": 9}, [1, 2, 0]),  # any k sorts, even one that drops nothing
        ({"min_ratio": 0.0225}, [1, 2]),  # the limit itself is kept
        ({"max_ratio": 0.0225}, [0, 2]),
        ({"min_ratio": 0.5}, []),
    ],
)
def test_filter_and_k(settings, kept):
    assert regions.select_boxes(BOXES, SCORES, (100, 100), **settings) == kept


@pytest.mark.parametrize(
    ("box", "size"),
    [
        ((0, 0, 50, 50), (1024, 1024)),
        # sqrt(1048576 * 0.5) = 724.1 -> 11.3 * 64 -> 704; 1448.2 -> 22.6 * 64 -> 1472
        ((10, 10, 110, 210), (704, 1472)),
        # sqrt(1048576 * 1.5) = 1254.1 -> 19.6 * 64 -> 1280; 836.1 -> 13.1 * 64 -> 832
        ((0, 0, 300, 200), (1280, 832)),
    ],
)
def test_strict_redraw_size(box, size):
    assert regions.redraw_size(box) == size


def test_redraw_size_override_and_refusals():
    assert regions.redraw_size((0, 0, 10, 30), override=(512, 768)) == (512, 768)
    with pytest.raises(regions.FacePassRegionError):
        regions.redraw_size((0, 0, 10, 10), override=(500, 512))
    with pytest.raises(regions.FacePassRegionError):
        regions.redraw_size((5, 5, 5, 20))


def test_mask_is_the_filled_box_and_grows_or_shrinks():
    mask = regions.box_mask((10, 20, 30, 40), (100, 100))
    assert mask.getbbox() == (10, 20, 31, 41)
    # An even kernel of 4 reaches one pixel before and two after.
    assert regions.dilate_erode(mask, 4).getbbox() == (9, 19, 33, 43)
    assert regions.dilate_erode(mask, -4).getbbox() == (12, 22, 30, 40)


def test_shrinking_does_not_eat_in_from_the_picture_edge():
    mask = regions.box_mask((0, 0, 20, 20), (100, 100))
    assert regions.dilate_erode(mask, -4).getbbox() == (0, 0, 20, 20)


def test_merge_joins_masks_and_keeps_the_first_boxes_shape():
    args = {"ad_mask_merge_invert": "Merge", "ad_dilate_erode": 0}
    merged = regions.plan_regions([(0, 0, 9, 9), (50, 50, 149, 249)], [0.9, 0.8], (300, 300), args)
    assert len(merged) == 1
    assert merged[0].mask.getbbox() == (0, 0, 150, 250)
    assert np.count_nonzero(np.array(merged[0].mask)) == 10 * 10 + 100 * 200
    assert merged[0].redraw_size == (1024, 1024)


def test_a_mask_eroded_away_shifts_the_shapes_as_forge_does():
    boxes = [(10, 10, 11, 11), (50, 50, 149, 249)]
    planned = regions.plan_regions(boxes, [0.9, 0.8], (300, 300), {"ad_dilate_erode": -4})
    assert len(planned) == 1
    assert planned[0].mask.getbbox() == (52, 52, 149, 249)
    assert planned[0].redraw_size == (1024, 1024)


def test_no_box_means_no_region_and_inverting_is_refused():
    assert regions.plan_regions([], [], (64, 64), {"ad_mask_merge_invert": "Merge"}) == []
    with pytest.raises(regions.FacePassRegionError):
        regions.plan_regions([], [], (64, 64), {"ad_mask_merge_invert": "Merge and Invert"})


@pytest.mark.parametrize(
    ("picture", "box", "crop"),
    [
        ((200, 100), (80, 40, 100, 60), (70, 30, 111, 71)),  # free on every side
        ((200, 100), (0, 40, 20, 60), (0, 30, 41, 71)),  # left edge: shifted right
        ((200, 100), (180, 40, 199, 60), (159, 30, 200, 71)),  # right edge: shifted left
        ((200, 30), (80, 5, 100, 25), (70, 0, 111, 30)),  # picture too low for a square
    ],
)
def test_crop_box_at_edges(picture, box, crop):
    mask = regions.box_mask(box, picture)
    assert regions.crop_box(mask, (1024, 1024), padding=10) == crop


def _noise(size):
    pixels = np.random.default_rng(7).integers(0, 200, (size[1], size[0], 3), dtype=np.uint8)
    return Image.fromarray(pixels)


def test_a_crop_that_cannot_reach_the_shape_has_stretched_edge_rows():
    region = regions.Region(regions.box_mask((80, 5, 100, 25), (200, 30)), (1024, 1024))
    crop = regions.cut_crop(_noise((200, 30)), region, blur=0, padding=10)
    # 41 x 30 fits 1024 wide as 749 rows, starting at row 512 - 749 // 2 = 138.
    pixels = np.array(crop.image)
    assert crop.image.size == crop.mask.size == (1024, 1024)
    assert (pixels[:138] == pixels[138]).all()
    assert (pixels[138 + 749 :] == pixels[138 + 749 - 1]).all()


@pytest.mark.parametrize("blur", [0, 4])
@pytest.mark.parametrize(
    ("picture", "box"),
    [((200, 100), (80, 40, 100, 60)), ((200, 100), (0, 0, 30, 20)), ((200, 30), (80, 5, 100, 25))],
)
def test_paste_back_leaves_every_other_pixel_alone(picture, box, blur):
    original = _noise(picture)
    mask = regions.box_mask(box, picture)
    crop = regions.cut_crop(original, regions.Region(mask, (512, 512)), blur=blur, padding=8)
    result = regions.paste_back(original, Image.new("RGB", (512, 512), (255, 0, 0)), crop)

    red, green, blue = ImageChops.difference(result, original).split()
    changed = np.array(ImageChops.lighter(ImageChops.lighter(red, green), blue)) != 0
    margin = blend_margin(blur)
    allowed = np.zeros_like(changed)
    left, top, right, bottom = mask.getbbox()
    allowed[max(top - margin, 0) : bottom + margin, max(left - margin, 0) : right + margin] = True
    assert not (changed & ~allowed).any()
    centre = ((left + right) // 2, (top + bottom) // 2)
    assert result.getpixel(centre) == (255, 0, 0)


def test_wrong_sizes_are_refused():
    region = regions.Region(regions.box_mask((1, 1, 5, 5), (32, 32)), (64, 64))
    with pytest.raises(regions.FacePassRegionError):
        regions.cut_crop(Image.new("RGB", (16, 16)), region, blur=0, padding=0)
    crop = regions.cut_crop(Image.new("RGB", (32, 32)), region, blur=0, padding=0)
    with pytest.raises(regions.FacePassRegionError):
        regions.paste_back(Image.new("RGB", (32, 32)), Image.new("RGB", (32, 32)), crop)
