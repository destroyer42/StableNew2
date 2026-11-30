"""What a job's recorded result says about one of its pictures, for a phone Learning test. Pure: no I/O.

A picture the owner picks is often a later stage's (ADetailer, upscale, img2img). A Learning test re-runs txt2img, so
the test starts from the txt2img picture under it: its own seed and variation seed, and the settings that stage was
really sent. The queued record is not enough for either: a pack job is queued with seed -1 and may name a scheduler
("automatic") that was resolved when it ran.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_TXT2IMG = "txt2img"
#: The txt2img settings a result records as sent, and the types accepted for each (the result is read as data).
_SENT: Mapping[str, tuple[type, ...]] = {
    "sampler_name": (str,),
    "scheduler": (str,),
    "steps": (int,),
    "cfg_scale": (int, float),
    "width": (int,),
    "height": (int,),
    "clip_skip": (int,),
}


@dataclass(frozen=True)
class Txt2imgRun:
    """The txt2img picture one of a job's pictures came from."""

    path: Path
    seed: int | None
    subseed: int | None
    #: The variation strength it was sent, or ``None`` when the result does not say.
    subseed_strength: float | None
    settings: Mapping[str, Any] = field(default_factory=dict)
    #: Parts of txt2img itself that a Learning test does not repeat (hires fix, refiner).
    extras: tuple[str, ...] = ()


@dataclass(frozen=True)
class Trace:
    """A picture followed back through the stages of the job that wrote it."""

    #: The stage that wrote the picture asked about ("" when the result does not say).
    picked: str = ""
    #: Every stage the job ran, in order.
    stages: tuple[str, ...] = ()
    txt2img: Txt2imgRun | None = None
    #: The picture an earlier job made, which this job's first stage started from.
    earlier: Path | None = None


def _variants(result: Any) -> list[Mapping[str, Any]]:
    found = result.get("variants") if isinstance(result, Mapping) else None
    return [item for item in found or () if isinstance(item, Mapping)]


def _written(variant: Mapping[str, Any]) -> list[Path]:
    """The pictures one stage wrote, in the order its seed lists use."""

    values = variant.get("all_paths") or variant.get("output_paths")
    if not isinstance(values, list | tuple) or not values:
        values = [variant.get("path") or variant.get("output_path")]
    return [Path(value).absolute() for value in values if isinstance(value, str) and value]


def _seed(listed: Any, single: Any, index: int) -> int | None:
    if isinstance(listed, list | tuple) and len(listed) > index:
        value = listed[index]
    else:
        value = single if index == 0 else None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 2**32:
        return None
    return value


def _txt2img(variant: Mapping[str, Any], path: Path, index: int) -> Txt2imgRun:
    config = variant.get("config")
    config = config if isinstance(config, Mapping) else {}
    dispatched = variant.get("dispatched_settings")
    dispatched = dispatched if isinstance(dispatched, Mapping) else {}
    settings = {}
    for key, types in _SENT.items():
        value = dispatched.get(key, config.get(key))
        if isinstance(value, types) and not isinstance(value, bool) and value != "":
            settings[key] = value
    strength = config.get("subseed_strength")
    extras = tuple(
        label
        for key, label in (("enable_hr", "hires fix"), ("use_refiner", "refiner"))
        if config.get(key) is True
    )
    return Txt2imgRun(
        path,
        _seed(variant.get("all_seeds"), variant.get("actual_seed"), index),
        _seed(variant.get("all_subseeds"), variant.get("actual_subseed"), index),
        float(strength)
        if isinstance(strength, int | float) and not isinstance(strength, bool)
        else None,
        settings,
        extras,
    )


def trace(result: Any, path: Path) -> Trace:
    """``path`` followed back, by each stage's recorded input, to the job's txt2img picture or to the earlier picture
    the job started from. A result that records neither gives an empty trace."""

    found = _variants(result)
    stages = tuple(
        dict.fromkeys(str(item.get("stage") or "") for item in found if item.get("stage"))
    )
    current, picked, seen = path.absolute(), "", set()
    while current not in seen:
        seen.add(current)
        step = next((item for item in found if current in _written(item)), None)
        if step is None:  # not written by this job: the picture it was given
            return Trace(picked, stages, earlier=current if picked else None)
        stage = str(step.get("stage") or "")
        picked = picked or stage
        if stage == _TXT2IMG:
            run = _txt2img(step, current, _written(step).index(current))
            return Trace(picked, stages, txt2img=run)
        source = step.get("input_image")
        if not isinstance(source, str) or not source:
            break
        current = Path(source).absolute()
    # A later stage that did not record its input: with a single txt2img picture it can only have come from that one.
    made = [item for item in found if item.get("stage") == _TXT2IMG]
    if picked and len(made) == 1 and len(_written(made[0])) == 1:
        return Trace(picked, stages, txt2img=_txt2img(made[0], _written(made[0])[0], 0))
    return Trace(picked, stages)


__all__ = ["Trace", "Txt2imgRun", "trace"]
