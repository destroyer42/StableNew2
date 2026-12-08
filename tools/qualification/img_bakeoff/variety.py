"""How different a checkpoint's three seeds of one prompt are (design section 8).

Three measures, each the mean over seed pairs: cosine distance of CLIP ViT-L/14 image embeddings (the local Hugging Face cache,
offline, CPU only, never downloaded), and two model-free ones that always run, the cosine distance of 32x32 pixels with their
mean removed and 1 minus the intersection of HSV colour histograms. A blocked card is not one of the pictures: callers leave it
out, so a checkpoint is not scored "samey" for painting the same card.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np
from PIL import Image

CLIP_MODEL = "openai/clip-vit-large-patch14"
_MEAN = (0.48145466, 0.4578275, 0.40821073)
_STD = (0.26862954, 0.26130258, 0.27577711)
#: ``paths -> (n, d) array`` of image embeddings.
Embedder = Callable[[Sequence[Path]], np.ndarray]


def clip_pixels(path: Path) -> np.ndarray:
    """CLIP's own preprocessing (shortest edge 224, centre crop), done here: the cached snapshot has no processor file."""

    with Image.open(path) as image:
        picture = image.convert("RGB")
        scale = 224 / min(picture.size)
        width, height = (max(224, round(side * scale)) for side in picture.size)
        picture = picture.resize((width, height), Image.Resampling.BICUBIC)
        left, top = (width - 224) // 2, (height - 224) // 2
        pixels = np.asarray(picture.crop((left, top, left + 224, top + 224)), dtype=np.float32)
    return ((pixels / 255.0 - _MEAN) / _STD).transpose(2, 0, 1).astype(np.float32)


def load_clip() -> Embedder:
    """The cached CLIP image tower on the CPU. Raises when torch, transformers or the cached files are not there."""

    import torch
    from transformers import CLIPVisionModelWithProjection
    from transformers.utils import logging

    # the cached files hold both towers; transformers would list every unused text weight
    verbosity = logging.get_verbosity()
    logging.set_verbosity_error()
    try:
        model = CLIPVisionModelWithProjection.from_pretrained(CLIP_MODEL, local_files_only=True)
    finally:
        logging.set_verbosity(verbosity)
    model.to("cpu").eval()

    def embed(paths: Sequence[Path], batch: int = 8) -> np.ndarray:
        found = []
        for start in range(0, len(paths), batch):
            pixels = np.stack([clip_pixels(p) for p in paths[start : start + batch]])
            with torch.inference_mode():
                found.append(model(pixel_values=torch.from_numpy(pixels)).image_embeds.numpy())
        return np.concatenate(found)

    return embed


def pixel_vector(path: Path) -> np.ndarray:
    with Image.open(path) as image:
        small = image.convert("RGB").resize((32, 32), Image.Resampling.BILINEAR)
        values = np.asarray(small, dtype=float).ravel()
    return values - values.mean()


def colour_histogram(path: Path) -> np.ndarray:
    import cv2

    with Image.open(path) as image:
        rgb = np.asarray(image.convert("RGB").resize((256, 256)), dtype=np.uint8)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
    counts = cv2.calcHist([hsv], [0, 1, 2], None, [8, 4, 4], [0, 180, 0, 256, 0, 256]).ravel()
    return counts / counts.sum()


def cosine_distance(a: np.ndarray, b: np.ndarray) -> float:
    length = float(np.linalg.norm(a) * np.linalg.norm(b))
    if length == 0:
        return 0.0 if np.allclose(a, b) else 1.0
    return 1.0 - float(a @ b) / length


def histogram_distance(a: np.ndarray, b: np.ndarray) -> float:
    return 1.0 - float(np.minimum(a, b).sum())


def mean_pairwise(
    vectors: Sequence[np.ndarray], distance: Callable[[np.ndarray, np.ndarray], float]
) -> float:
    return float(np.mean([distance(a, b) for a, b in itertools.combinations(vectors, 2)]))
