"""The four reference scenes, drawn with PIL (no people, no personal pictures; the same bytes on every run).

Each scene is 1024x1024 so the control map has the size of the image (no geometry advisory). Flat shapes with a few
gradients give Canny clean edges and Depth a readable near/far order.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 1024


def _gradient(
    draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], top: int, bottom: int
) -> None:
    x0, y0, x1, y1 = box
    span = max(1, y1 - y0)
    for y in range(y0, y1):
        shade = round(top + (bottom - top) * (y - y0) / span)
        draw.line([(x0, y), (x1, y)], fill=(shade, shade, shade))


def _building(draw: ImageDraw.ImageDraw) -> None:
    _gradient(draw, (0, 0, SIZE, 840), 235, 175)  # sky
    draw.rectangle([0, 840, SIZE, SIZE], fill=(110, 110, 110))  # street
    draw.rectangle(
        [140, 300, 884, 840], fill=(165, 165, 165), outline=(30, 30, 30), width=6
    )  # facade
    draw.polygon(
        [(110, 300), (512, 120), (914, 300)], fill=(95, 95, 95), outline=(30, 30, 30)
    )  # roof
    draw.rectangle(
        [452, 150, 572, 270], fill=(225, 225, 225), outline=(30, 30, 30), width=6
    )  # clock face
    draw.ellipse([472, 170, 552, 250], outline=(30, 30, 30), width=6)
    for row in range(2):  # windows
        for col in range(5):
            if row == 1 and col == 2:
                continue
            x, y = 190 + col * 135, 360 + row * 230
            draw.rectangle(
                [x, y, x + 80, y + 140], fill=(70, 70, 70), outline=(20, 20, 20), width=5
            )
            draw.line([(x + 40, y), (x + 40, y + 140)], fill=(20, 20, 20), width=4)
    draw.rectangle([452, 640, 572, 840], fill=(60, 60, 60), outline=(20, 20, 20), width=6)  # door
    for step in range(3):  # steps
        draw.rectangle(
            [420 - step * 20, 840 + step * 22, 604 + step * 20, 862 + step * 22],
            fill=(140 - step * 10,) * 3,
        )


def _room(draw: ImageDraw.ImageDraw) -> None:
    draw.rectangle([0, 0, SIZE, 640], fill=(205, 205, 205))  # back wall
    draw.polygon([(0, 640), (SIZE, 640), (SIZE, SIZE), (0, SIZE)], fill=(130, 130, 130))  # floor
    for k in range(1, 8):  # floor boards in perspective
        draw.line([(512, 640), (k * 146 - 60, SIZE)], fill=(95, 95, 95), width=3)
    draw.rectangle(
        [620, 150, 900, 470], fill=(245, 245, 245), outline=(40, 40, 40), width=10
    )  # window
    draw.line([(760, 150), (760, 470)], fill=(40, 40, 40), width=8)
    draw.line([(620, 310), (900, 310)], fill=(40, 40, 40), width=8)
    draw.rectangle(
        [90, 120, 300, 640], fill=(120, 120, 120), outline=(30, 30, 30), width=6
    )  # bookshelf
    for shelf in range(5):
        y = 120 + shelf * 104
        draw.line([(90, y), (300, y)], fill=(30, 30, 30), width=6)
        for book in range(6):
            draw.rectangle(
                [100 + book * 32, y + 12, 118 + book * 32, y + 100],
                fill=(60 + 25 * ((book + shelf) % 4),) * 3,
            )
    draw.rectangle(
        [330, 620, 800, 660], fill=(90, 90, 90), outline=(25, 25, 25), width=5
    )  # table top
    for x in (350, 760):
        draw.rectangle([x, 660, x + 24, 860], fill=(80, 80, 80), outline=(25, 25, 25), width=4)
    draw.polygon(
        [(535, 620), (595, 620), (575, 520), (555, 520)], fill=(230, 230, 230), outline=(25, 25, 25)
    )  # lamp


def _still(draw: ImageDraw.ImageDraw) -> None:
    _gradient(draw, (0, 0, SIZE, 560), 215, 175)  # wall
    draw.rectangle([0, 560, SIZE, SIZE], fill=(120, 120, 120))  # table
    draw.line([(0, 560), (SIZE, 560)], fill=(40, 40, 40), width=5)
    draw.ellipse([260, 640, 760, 760], fill=(80, 80, 80))  # bowl shadow
    draw.pieslice(
        [280, 520, 740, 780], 0, 180, fill=(185, 185, 185), outline=(30, 30, 30), width=6
    )  # bowl
    for i, (x, y) in enumerate(
        [(380, 500), (470, 470), (560, 500), (650, 520), (440, 540), (560, 545)]
    ):
        draw.ellipse(
            [x - 50, y - 50, x + 50, y + 50],
            fill=(150 + 15 * (i % 3),) * 3,
            outline=(30, 30, 30),
            width=4,
        )
    draw.rectangle(
        [800, 330, 880, 700], fill=(95, 95, 95), outline=(30, 30, 30), width=5
    )  # bottle body
    draw.rectangle(
        [825, 220, 855, 330], fill=(95, 95, 95), outline=(30, 30, 30), width=5
    )  # bottle neck
    draw.ellipse([90, 400, 250, 700], fill=(170, 170, 170), outline=(30, 30, 30), width=6)  # jug
    draw.rectangle([140, 350, 200, 420], fill=(170, 170, 170), outline=(30, 30, 30), width=5)
    draw.arc([210, 440, 320, 600], -80, 80, fill=(30, 30, 30), width=8)  # handle


def _street(draw: ImageDraw.ImageDraw) -> None:
    _gradient(draw, (0, 0, SIZE, 520), 225, 190)  # sky
    draw.rectangle([0, 520, SIZE, SIZE], fill=(105, 105, 105))  # pavement
    draw.polygon([(380, 520), (644, 520), (SIZE, SIZE), (0, SIZE)], fill=(115, 115, 115))  # road
    draw.line([(512, 520), (512, SIZE)], fill=(200, 200, 200), width=6)
    draw.polygon(
        [(0, 0), (380, 330), (380, 520), (0, 760)], fill=(150, 150, 150), outline=(30, 30, 30)
    )  # left row
    draw.polygon(
        [(SIZE, 0), (644, 330), (644, 520), (SIZE, 760)], fill=(135, 135, 135), outline=(30, 30, 30)
    )
    for k in range(4):  # windows following the perspective
        t = 0.15 + k * 0.2
        lx, ly = int(380 * t), int(330 * t + 80 * (1 - t))
        draw.rectangle(
            [lx, ly + 90, lx + 70 - k * 12, ly + 190 - k * 20],
            fill=(60, 60, 60),
            outline=(20, 20, 20),
        )
        rx = SIZE - lx
        draw.rectangle(
            [rx - 70 + k * 12, ly + 90, rx, ly + 190 - k * 20],
            fill=(60, 60, 60),
            outline=(20, 20, 20),
        )
    draw.rectangle(
        [450, 330, 574, 520], fill=(175, 175, 175), outline=(30, 30, 30), width=3
    )  # far building
    for x, y, h in ((240, 700, 360), (800, 700, 360), (400, 560, 150), (624, 560, 150)):
        draw.line([(x, y), (x, y - h)], fill=(25, 25, 25), width=max(4, h // 40))
        draw.ellipse(
            [x - h // 14, y - h - h // 10, x + h // 14, y - h + h // 10], fill=(245, 245, 245)
        )


SCENES: dict[str, Callable[[ImageDraw.ImageDraw], None]] = {
    "building": _building,
    "room": _room,
    "still": _still,
    "street": _street,
}


def draw_reference(reference: str, path: Path) -> Path:
    """Draw one scene to ``path`` (PNG, 1024x1024, RGB)."""

    image = Image.new("RGB", (SIZE, SIZE), (255, 255, 255))
    SCENES[reference](ImageDraw.Draw(image))
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG", compress_level=6)
    return path
