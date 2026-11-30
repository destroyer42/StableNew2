"""``phone_source.trace``: the txt2img picture under a job's later stages, from its recorded result. Pure."""

from __future__ import annotations

from pathlib import Path

from src.learning.phone_source import trace

BASE = Path("C:/runs/a/base.png").absolute()
FIXED = Path("C:/runs/a/fixed.png").absolute()
BIG = Path("C:/runs/a/big.png").absolute()


def made(*paths: Path, **changes):
    return {
        "stage": "txt2img",
        "all_paths": [str(path) for path in paths],
        "actual_seed": 7,
        "config": {"steps": 20, "scheduler": "automatic", "enable_hr": True},
        "dispatched_settings": {"scheduler": "Karras"},
        **changes,
    }


def later(stage: str, path: Path, source: Path | None):
    return {"stage": stage, "path": str(path), **({"input_image": str(source)} if source else {})}


def test_each_stage_is_followed_back_by_its_recorded_input():
    result = {
        "variants": [made(BASE), later("adetailer", FIXED, BASE), later("upscale", BIG, FIXED)]
    }

    found = trace(result, BIG)

    assert (found.picked, found.stages) == ("upscale", ("txt2img", "adetailer", "upscale"))
    assert found.txt2img is not None and found.earlier is None
    assert (found.txt2img.path, found.txt2img.seed, found.txt2img.subseed) == (BASE, 7, None)
    # What was sent wins over what was asked; hires fix is named as not repeated.
    assert found.txt2img.settings == {"steps": 20, "scheduler": "Karras"}
    assert found.txt2img.extras == ("hires fix",)


def test_a_stage_without_its_input_falls_back_only_to_a_single_txt2img_picture():
    only = {"variants": [made(BASE), later("upscale", BIG, None)]}
    assert trace(only, BIG).txt2img is not None

    two = {"variants": [made(BASE, FIXED), later("upscale", BIG, None)]}
    assert trace(two, BIG).txt2img is None


def test_a_job_that_started_from_a_picture_names_it():
    result = {"variants": [later("adetailer", FIXED, BASE), later("upscale", BIG, FIXED)]}

    found = trace(result, BIG)

    assert (found.picked, found.txt2img, found.earlier) == ("upscale", None, BASE)


def test_a_result_that_says_nothing_about_the_picture_gives_an_empty_trace():
    for result in (None, {}, {"variants": "no"}, {"variants": [made(BASE)]}):
        found = trace(result, BIG)
        assert (found.picked, found.txt2img, found.earlier) == ("", None, None), result


def test_a_seed_that_is_not_a_seed_is_not_used():
    found = trace({"variants": [made(BASE, actual_seed=-1)]}, BASE)

    assert found.txt2img is not None and found.txt2img.seed is None
