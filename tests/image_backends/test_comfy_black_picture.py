"""An all-black picture from ComfyUI fails the job; a dark one is a picture (CPU only: no ComfyUI, model or GPU)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from src.image_backends.comfy_image_backend import ComfyImageExecutionError
from tests.helpers.comfy_image_fakes import Pipeline
from tests.image_backends.test_comfy_sdxl_backend_381 import make_backend, request
from tests.image_backends.test_comfy_sdxl_img2img import SIZE, Client, _request

pytestmark = pytest.mark.usefixtures("isolated_cwd")


class Painted(Client):
    """Answers every prompt with one given picture."""

    def __init__(self, picture: Image.Image) -> None:
        super().__init__()
        self.picture = picture

    def download_view(self, filename: str, destination: Any, **kw: Any) -> Path:
        target = super().download_view(filename, destination, **kw)
        self.picture.save(target)
        return target


def _night(*, light: tuple[int, int, int], size: tuple[int, int]) -> Image.Image:
    picture = Image.new("RGB", SIZE, (0, 0, 0))
    picture.paste(light, (500, 300, 500 + size[0], 300 + size[1]))
    return picture


def _stage_request(tmp_path: Path, stage: str):
    return request(tmp_path) if stage == "txt2img" else _request(tmp_path)


@pytest.mark.parametrize("stage", ["txt2img", "img2img"])
@pytest.mark.parametrize("level", [0, 3])
def test_an_all_black_picture_fails_with_a_reason_and_is_not_saved_or_tried_again(
    tmp_path: Path, stage: str, level: int
) -> None:
    client = Painted(Image.new("RGB", SIZE, (level, level, level)))
    backend, _, manager, _ = make_backend(tmp_path, client=client)

    with pytest.raises(ComfyImageExecutionError, match="entirely black picture") as caught:
        backend.execute(Pipeline(), _stage_request(tmp_path, stage))

    assert caught.value.code == "black_picture"
    for words in ("VAE", "CLIP skip", "Forge"):
        assert words in str(caught.value)
    assert len(client.payloads) == 1 and manager.stops == 1
    assert not [path for path in (tmp_path / "run").rglob("*") if path.is_file()]


@pytest.mark.parametrize("stage", ["txt2img", "img2img"])
@pytest.mark.parametrize(
    "picture",
    [
        Image.new("RGB", SIZE, (4, 2, 1)),
        _night(light=(9, 9, 14), size=(200, 80)),
        _night(light=(90, 80, 40), size=(2, 2)),
    ],
    ids=["evenly-dark", "faint-shape", "one-small-light"],
)
def test_a_very_dark_but_real_picture_is_kept(
    tmp_path: Path, stage: str, picture: Image.Image
) -> None:
    backend, *_ = make_backend(tmp_path, client=Painted(picture))

    result = backend.execute(Pipeline(), _stage_request(tmp_path, stage))

    assert result is not None and Path(result.output_paths[0]).is_file()
