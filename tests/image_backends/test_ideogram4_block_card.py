"""The "blocked by safety filter" card is a failed picture, and nothing else is taken for it (made-up pictures only)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from src.image_backends.diffusers_backend import Ideogram4ExecutionError
from src.image_backends.ideogram4_block_card import BLOCKED_CODE, is_block_card
from tests.image_backends import test_diffusers_backend_120 as base

GREY = 114
WORDS = "Image blocked by safety filter"


def card(path: Path, size: tuple[int, int] = (832, 1216), at: float = 0.5) -> Path:
    """A grey picture with one line of light text, about 83 % of the width, at this share of the height."""

    width, height = size
    image = Image.new("RGB", size, (GREY, GREY, GREY))
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(100)
    font = ImageFont.load_default(100 * 0.8 * width / draw.textlength(WORDS, font=font))
    draw.text((width / 2, height * at), WORDS, font=font, fill=(215, 215, 210), anchor="mm")
    image.save(path)
    return path


def foggy(path: Path) -> Path:
    """A grey foggy scene: a soft gradient, grain, dark shapes and a pale sun in the middle."""

    height, width = 1216, 832
    rng = np.random.default_rng(1)
    luma = np.linspace(95, 150, height)[:, None] + rng.normal(0, 3, (height, width))
    image = Image.fromarray(np.clip(luma, 0, 255).astype(np.uint8)).convert("RGB")
    draw = ImageDraw.Draw(image)
    draw.ellipse((330, 540, 500, 700), fill=(205, 205, 205))
    for left in (60, 250, 640):
        draw.polygon([(left, 1000), (left + 40, 700), (left + 80, 1000)], fill=(70, 70, 72))
    image.save(path)
    return path


@pytest.mark.parametrize("size", [(832, 1216), (1024, 1024), (1344, 768), (768, 1344), (512, 512)])
def test_the_card_is_recognised_at_every_shape(tmp_path: Path, size: tuple[int, int]) -> None:
    assert is_block_card(card(tmp_path / "card.png", size))


def test_grey_pictures_that_are_not_the_card_are_left_alone(tmp_path: Path) -> None:
    assert not is_block_card(foggy(tmp_path / "fog.png"))
    Image.new("RGB", (832, 1216), (GREY, GREY, GREY)).save(tmp_path / "plain.png")
    assert not is_block_card(tmp_path / "plain.png")
    # A caption near the bottom of a flat grey backdrop is a picture someone asked for.
    assert not is_block_card(card(tmp_path / "low.png", at=0.9))
    assert not is_block_card(tmp_path / "absent.png")


class CardRunner(base.FakeRunner):
    """The fake model process, then the block card over the pictures at these positions."""

    def __init__(self, *positions: int) -> None:
        super().__init__()
        self.positions = positions

    def __call__(self, args: list[str], **kwargs: Any):
        outcome = super().__call__(args, **kwargs)
        for position in self.positions:
            card(Path(args[3]) / f"image_{position:02d}.png", (512, 512))
        return outcome


def test_a_job_with_only_cards_fails_with_the_reason_and_files_nothing(tmp_path: Path) -> None:
    runner = CardRunner(0, 1)
    with pytest.raises(Ideogram4ExecutionError, match="blocked by safety filter") as caught:
        base.backend(tmp_path, runner).execute(base.Pipeline(), base.request(tmp_path))
    assert caught.value.code == BLOCKED_CODE and len(runner.calls) == 1
    assert not list(tmp_path.glob("run/**/*.png"))


def test_the_real_pictures_beside_a_card_are_kept(tmp_path: Path) -> None:
    result = base.backend(tmp_path, CardRunner(0)).execute(base.Pipeline(), base.request(tmp_path))
    assert [Path(path).name for path in result.output_paths] == ["txt2img_p01_batch1.png"]
    raw = result.raw_result
    assert (raw["seed"], raw["expected_images"], raw["saved_images"]) == (101, 2, 1)
    assert raw["partial_success"] is True and raw["ideogram4"]["blocked_seeds"] == [100]
