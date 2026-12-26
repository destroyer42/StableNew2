"""What the nightly check asks of a finished picture or clip. No AI and no backend: it reads the written file."""

from __future__ import annotations

from pathlib import Path

#: A picture darker on average than this (0-255) counts as black.
BLACK_MEAN = 6.0
#: A picture whose values vary less than this is one flat colour.
FLAT_STDDEV = 2.0
#: Two pictures of one seed that differ less than this on average are the same picture.
SAME_PICTURE = 1.0


def picture_problem(path: Path, size: tuple[int, int] | None) -> str:
    """Why ``path`` is not the picture that was asked for, or ``""``: readable, not black, the size, its tags."""

    from PIL import Image, ImageStat

    from src.utils.image_metadata import read_image_metadata

    try:
        with Image.open(path) as image:
            grey = image.convert("L")
            got = grey.size
            stat = ImageStat.Stat(grey)
    except (OSError, ValueError, SyntaxError) as exc:
        return f"the picture cannot be read ({type(exc).__name__})"
    if stat.mean[0] < BLACK_MEAN:
        return "the picture is black"
    if stat.stddev[0] < FLAT_STDDEV:
        return "the picture is one flat colour"
    if size is not None and got != size:
        return f"the picture is {got[0]}x{got[1]}, not {size[0]}x{size[1]}"
    try:
        tags = read_image_metadata(path)
    except (OSError, ValueError, KeyError):
        tags = {}
    return "" if _has_tags(tags) else "the picture has no StableNew tags"


def clip_problem(path: Path) -> str:
    """The same questions of a clip: it decodes, its first frame is not black, and it carries tags."""

    import subprocess

    from src.pipeline.video import resolve_ffmpeg_executable
    from src.video.container_metadata import read_video_container_metadata

    ffmpeg = resolve_ffmpeg_executable()
    if not ffmpeg:
        return "ffmpeg is not installed, so the clip cannot be checked"
    frame = path.with_suffix(".check.png")
    try:
        subprocess.run(
            [str(ffmpeg), "-y", "-v", "error", "-i", str(path), "-frames:v", "1", str(frame)],
            capture_output=True,
            timeout=120,
            check=True,
        )
        from PIL import Image, ImageStat

        with Image.open(frame) as image:
            mean = ImageStat.Stat(image.convert("L")).mean[0]
    except (OSError, subprocess.SubprocessError):
        return "the clip cannot be read"
    finally:
        frame.unlink(missing_ok=True)
    if mean < BLACK_MEAN:
        return "the clip starts black"
    try:
        tags = read_video_container_metadata(path)
    except (OSError, ValueError, KeyError):
        tags = {}
    return "" if tags else "the clip has no tags"


def _has_tags(tags: dict[str, str]) -> bool:
    return any("stablenew" in key.lower() or key.lower() == "parameters" for key in tags)


def same_picture(first: Path, second: Path) -> bool:
    """Whether two pictures are, to the eye, one picture: the part that was left out changed nothing."""

    from PIL import Image, ImageChops, ImageStat

    with Image.open(first) as one, Image.open(second) as two:
        a, b = one.convert("RGB"), two.convert("RGB")
        if a.size != b.size:
            return False
        return bool(sum(ImageStat.Stat(ImageChops.difference(a, b)).mean) / 3 < SAME_PICTURE)
