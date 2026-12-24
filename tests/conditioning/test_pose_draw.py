"""REFPACK-POSE-SET: the app draws the pinned OpenPose set and adds it to the library without duplicates."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from PIL import Image

from src.conditioning import pose_draw
from src.conditioning.openpose_library import add_pose_set, list_pose_set, read_library_image
from src.conditioning.pose_set_service import make_pose_set
from tools.qualification.char_lib_cls1 import poses as qualification

#: The ref-pack pilot's 12 pinned pictures (decoded-pixel SHA-256, drawn by the qualification tool).
PILOT_PINS = {
    "stand_yaw00": "24811e2c87ccdf96e85b00eec933ec41e609086da22836fce2274cc0edd6e0d1",
    "stand_yaw30": "b0a540bb3602d2356c2fb57b31a13d7d9314ba2147bb8b2f2af88f89b957ed86",
    "stand_yaw60": "e53e1668e7d56746ac80f76c023b2cfc2fb817b653eaf0e841f48c0722500f56",
    "stand_yaw90": "51f79eb5078249f5f2cd99b4d94fc28ba000c6385d4721c23ba8094592281b9f",
    "apose_yaw00": "e5644953502f9c33163288ad17c44c8a816e0c505b7687a876c9ce06acf9a34f",
    "apose_yaw30": "8e315c14af2f3dd2af3a06886308cc03258351e571c270bceb36149f524836b0",
    "apose_yaw60": "5e0bbe2760e5aaa1289342f44aecf02bc84c5e011662fe199e9a56873c042adf",
    "apose_yaw90": "c92457540c85540252c9d0b7b9c7a1a4279e8d71e4e1ab6a7628bdbd59a8509b",
    "wave_yaw00": "6ee829fecfb242b662126972489719b1f0de8e16c1c5533bff3de8ae1201e36b",
    "wave_yaw30": "e3ad4d8d01876244ecdcd758e45e8ffc537b72d4b71c1210319d8804e0cfe043",
    "wave_yaw60": "f9ceea198a9e8e02702952a285fa0654cc867f35c586a0c1a5b7e60e676e7395",
    "wave_yaw90": "55f23e0c7dae73c702b14baa69b2a8e0a6de6e1a1742c4bb8b24d728c21d90b7",
}


@pytest.mark.parametrize("name", sorted(PILOT_PINS))
def test_port_draws_the_same_pixels_as_the_qualification_tool(name: str) -> None:
    body, yaw_text = name.split("_yaw")
    yaw = int(yaw_text)
    ours = pose_draw.draw(body, yaw)
    theirs = qualification.render_pose(pose_draw.keypoints(body, yaw), pose_draw.DEFAULT_SIZE)
    assert ours.tobytes() == theirs.tobytes()
    assert pose_draw.pixels_sha256(ours) == qualification.pixels_sha256(theirs) == PILOT_PINS[name]


def test_set_shape_and_pins_cover_every_picture() -> None:
    assert len(pose_draw.BODIES) == 6
    assert len(pose_draw.ANGLES) == 15  # yaw 0, +-15/30/45/60/90, pitch +-15 at yaw 0 and 30
    pins = pose_draw.load_pins()
    ids = [pose_draw.pose_id(*item) for item in pose_draw.all_ids()]
    assert sorted(pins) == sorted(ids) and len(set(pins.values())) == len(pins) == 90


def test_every_picture_matches_its_pin_and_is_deterministic() -> None:
    pins = pose_draw.load_pins()
    for body, yaw, pitch in pose_draw.all_ids():
        image = pose_draw.draw(body, yaw, pitch)
        assert image.size == (768, 1024)
        assert pose_draw.pixels_sha256(image) == pins[pose_draw.pose_id(body, yaw, pitch)]


def test_other_sizes_scale_and_stay_deterministic() -> None:
    first = pose_draw.draw("walk", -30, 15, (512, 683))
    again = pose_draw.draw("walk", -30, 15, (512, 683))
    assert first.size == (512, 683) and first.tobytes() == again.tobytes()
    with pytest.raises(pose_draw.PoseDrawError):
        pose_draw.draw("stand", 0, 0, (100, 100))


def test_choice_is_checked_and_canonical() -> None:
    one = pose_draw.selection(["wave", "stand"], [(30, 0), (0, 0)])
    two = pose_draw.selection(["stand", "wave"], [(0, 0), (30, 0)])
    assert one == two
    for bad in (
        {"bodies": ["dance"]},
        {"angles": [(20, 0)]},
        {"bodies": []},
    ):
        with pytest.raises(pose_draw.PoseDrawError):
            pose_draw.selection(**bad)


def test_names_say_pose_and_angle() -> None:
    assert pose_draw.library_name("stand", 0, 0, (768, 1024)) == "app_made/refpack_stand_yaw00.png"
    assert (
        pose_draw.library_name("seated", -45, 0, (768, 1024))
        == "app_made/refpack_seated_yawm45.png"
    )
    assert (
        pose_draw.library_name("apose", 30, -15, (512, 683))
        == "app_made/refpack_apose_yaw30_pitchd15_512x683.png"
    )


def test_library_add_is_idempotent_and_readable(tmp_path: Path) -> None:
    choice = pose_draw.selection(["stand", "wave"], [(0, 0), (30, 0), (0, 15)])
    first = add_pose_set(tmp_path, choice)
    assert len(first.written) == 6 and not first.present and not first.rewritten
    again = add_pose_set(tmp_path, choice)
    assert not again.written and len(again.present) == 6
    assert len(list_pose_set(tmp_path)) == 6  # no duplicates
    _path, validated = read_library_image(tmp_path, "app_made/refpack_stand_yaw30.png")
    assert (validated.width, validated.height, validated.image_format) == (768, 1024, "PNG")
    # a changed file is redrawn, never duplicated
    changed = tmp_path / "app_made" / "refpack_stand_yaw00.png"
    Image.new("RGB", (768, 1024), (9, 9, 9)).save(changed)
    healed = add_pose_set(tmp_path, choice)
    assert healed.rewritten == ("app_made/refpack_stand_yaw00.png",)
    assert len(list_pose_set(tmp_path)) == 6


class _Registry:
    def __init__(self, root: Path) -> None:
        self.webui_root = root

    def supported_roots(self) -> list:
        return []

    def refresh(
        self, **_kwargs: object
    ) -> None:  # pragma: no cover - not reached without a folder kind
        raise AssertionError


@pytest.mark.parametrize("size", [(768, 1024), (1024, 768)])
def test_service_makes_the_same_set_for_the_same_choice(
    tmp_path: Path, size: tuple[int, int]
) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    for root in (a, b):
        make_pose_set(
            ["wave", "stand"],
            [(30, 0), (0, 0)],
            size,
            registry_factory=lambda root=root: _Registry(root),
        )
    names_a = sorted(p.name for p in (a / "models" / "OpenPose" / "app_made").iterdir())
    names_b = sorted(p.name for p in (b / "models" / "OpenPose" / "app_made").iterdir())
    assert names_a == names_b and len(names_a) == 4
    for name in names_a:
        assert (a / "models" / "OpenPose" / "app_made" / name).read_bytes() == (
            b / "models" / "OpenPose" / "app_made" / name
        ).read_bytes()


def _joint(image: Image.Image, index: int) -> tuple[float, float]:
    """Where a joint dot landed in the picture (only the joint dots use the full colour)."""

    width = image.width
    found = [
        (n % width, n // width)
        for n, pixel in enumerate(image.getdata())
        if pixel == pose_draw.COLORS[index]
    ]
    assert found, f"joint {index} is not in the picture"
    xs, ys = zip(*found, strict=True)
    return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2


@pytest.mark.parametrize("size", [(1024, 768), (1216, 832), (1024, 1024), (2048, 512)])
def test_landscape_and_square_keep_the_figure_proportions(size: tuple[int, int]) -> None:
    def shoulders_and_torso(image: Image.Image) -> tuple[float, float]:
        right, left, neck, hip = (_joint(image, index) for index in (2, 5, 1, 8))
        return left[0] - right[0], hip[1] - neck[1]

    base_width, base_torso = shoulders_and_torso(pose_draw.draw("stand"))
    width, torso = shoulders_and_torso(pose_draw.draw("stand", size=size))
    assert width == pytest.approx(torso * base_width / base_torso, abs=2)


@pytest.mark.parametrize("size", [(1024, 768), (1024, 1024), (2048, 256)])
def test_wide_canvas_figure_is_centred_and_inside_with_the_portrait_margins(
    size: tuple[int, int],
) -> None:
    width, height = size
    scale = height / 1024
    left = (width - 768 * scale) / 2
    for body, yaw, pitch in pose_draw.all_ids():
        base = pose_draw.keypoints(body, yaw, pitch)
        placed = pose_draw.canvas_keypoints(body, yaw, pitch, size)
        for (bx, by), (x, y) in zip(base, placed, strict=True):
            assert (x, y) == pytest.approx((left + bx * scale, by * scale))
            assert 0 <= x < width and 0 <= y < height


#: One digest over all 90 pictures at portrait sizes, taken before the landscape fix (768x1024 has its own pins).
PORTRAIT_DIGESTS = {
    (832, 1216): "62a26d88f199e41fb04a376e5dc0aea6a0ca4edd4cb5b9c704ea02a1ed1cf7d8",
    (512, 683): "4147269255fd1f5f4c30570eeed9175769dbdbb5694be09d2d4e5be7475d1f60",
    (512, 2048): "f11cad09adfa3d9e9d1f9680f9e8271cfb5a029d0eb4c2ab82b23cff77a592da",
    (1023, 1024): "ba4a785c52992639238494c1da29a59c2760ba1a6ea6a96da6ffc18efd02c44c",
}


@pytest.mark.parametrize("size", sorted(PORTRAIT_DIGESTS))
def test_portrait_pixels_are_what_they_were(size: tuple[int, int]) -> None:
    digest = hashlib.sha256()
    for body, yaw, pitch in pose_draw.all_ids():
        digest.update(pose_draw.pixels_sha256(pose_draw.draw(body, yaw, pitch, size)).encode())
    assert digest.hexdigest() == PORTRAIT_DIGESTS[size]
