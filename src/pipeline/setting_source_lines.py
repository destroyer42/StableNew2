"""UXM-05: "What will run, and why" in words: the lines the Preview shows for the maps of ``setting_sources``.

Pure text, one place for the words. The short list names what the operator would not expect or did themself; everything
that simply comes from the pack or the program is counted, and listed by "Show all".
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from src.pipeline.setting_sources import (
    APP,
    CHANGED,
    DRAWN,
    LEFT_OUT,
    PACK,
    PACK_MODEL,
    PAGE,
    PROGRAM,
    RECIPE,
    RULES,
    TYPED,
    Source,
    same,
)
from src.pipeline.unread_settings import BY as UNREAD_BY
from src.pipeline.unread_settings import LABELS as UNREAD_LABELS

SHORT_LINES = 8
NOT_RECORDED = "Source not recorded."
#: What the settings of the Pipeline tab are called on the PC itself and on the phone.
PC_PAGE = "the Pipeline page"
PHONE_PAGE = "the PC's page"

_WHERE: Mapping[str, str] = {
    PROGRAM: "the program",
    APP: "from the app's settings",
    PAGE: "from {page}",
    PACK: "the pack",
    PACK_MODEL: "the pack, for this model",
    RECIPE: "the model's recipe",
    CHANGED: "changed here",
    TYPED: "typed here",
    RULES: "replaced by the model's rules",
    DRAWN: "drawn for each picture",
}
#: What the replaced value is introduced with. The program's own default is no news, so it has none.
_WAS: Mapping[str, str] = {
    APP: "the app's settings say {}",
    PAGE: "{page} says {}",
    PACK: "the pack says {}",
    PACK_MODEL: "the pack says {} for this model",
    RECIPE: "the model's recipe says {}",
    CHANGED: "you set {}",
    TYPED: "you set {}",
}
_LABELS: Mapping[str, str] = {
    "model": "Model",
    "vae": "VAE",
    "size": "Size",
    "width": "Width",
    "height": "Height",
    "sampler": "Sampler",
    "scheduler": "Scheduler",
    "steps": "Steps",
    "cfg_scale": "CFG",
    "clip_skip": "CLIP skip",
    "seed": "Seed",
    "subseed_strength": "Variation strength",
    "images_per_prompt": "Pictures per prompt",
    "loop_count": "Repeats",
    "output_dir": "Output folder",
    "hires": "Hires fix",
    "refiner": "Refiner",
    "img2img": "Picture to picture",
    "adetailer": "Face pass",
    "upscale": "Upscale",
    "global_positive": "Global positive words",
    "global_negative": "Global negative words",
    "matrix": "Matrix words",
    "recipe_words": "Recipe words",
    "recipe_loras": "Recipe LoRAs",
    "loras_left_out": "LoRAs left out",
    "negative_prompt": "Negative prompt",
    **UNREAD_LABELS,
}
_ADDED = ("global_positive", "global_negative", "recipe_words")
#: Order of the short list: replaced and not used first, then the operator's own, the recipe, the page.
_SHORT_ORDER = (RULES, LEFT_OUT, CHANGED, TYPED, RECIPE, PAGE, APP)


@dataclass(frozen=True, slots=True)
class SourceLines:
    #: Always shown, at most ``SHORT_LINES`` and the closing sentences.
    short: tuple[str, ...] = ()
    #: "Show all": one line per setting.
    full: tuple[str, ...] = ()


def _value(name: str, value: Any) -> str:
    if isinstance(value, bool):
        if name in _ADDED:
            return "added" if value else "not added"
        return "on" if value else "off"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _line(name: str, source: Source, visible: bool, page: str) -> str:
    label = _LABELS.get(name, name)
    if source.unused:
        return f"{label}: not used by {UNREAD_BY.get(name, 'this model')}"
    if isinstance(
        source.value, tuple
    ):  # LoRA names are asset names: a count in hidden-content mode
        count = len(source.value)
        names = ", ".join(source.value) if visible else f"{count} (names hidden)"
        tail = "do not fit this model" if source.layer == LEFT_OUT else _WHERE[source.layer]
        return f"{label} {names}: {tail}"
    if source.layer == DRAWN and name in ("seed", "matrix"):
        return f"{label}: {_WHERE[DRAWN]}"
    where = _WHERE.get(source.layer, source.layer).replace("{page}", page)
    line = f"{label} {_value(name, source.value)}: {where}"
    was = _WAS.get(source.was_layer)
    if was is None or source.was in (None, ""):
        return line
    if source.layer == RULES and source.was_layer == PAGE and page == PC_PAGE:
        was = _WAS[CHANGED]
    return f"{line} ({was.replace('{page}', page).format(_value(name, source.was))})"


def _with_size(sources: Mapping[str, Source]) -> dict[str, Source]:
    """Width and height as one "Size" where one layer gave both."""

    width, height = sources.get("width"), sources.get("height")
    if width is None or height is None or width.layer != height.layer:
        return dict(sources)
    replaced = [side for side in (width, height) if side.was_layer]
    size = Source(f"{_value('', width.value)} x {_value('', height.value)}", width.layer)
    if replaced and len({side.was_layer for side in replaced}) == 1:
        old = [side.was if side.was_layer else side.value for side in (width, height)]
        size = replace(
            size,
            was=f"{_value('', old[0])} x {_value('', old[1])}",
            was_layer=replaced[0].was_layer,
        )
    result: dict[str, Source] = {}
    for name, source in sources.items():
        if name == "width":
            result["size"] = size
        elif name != "height":
            result[name] = source
    return result


def _agree(left: Source, right: Source) -> bool:
    if left.layer != right.layer or left.unused != right.unused:
        return False
    if isinstance(left.value, tuple) or isinstance(right.value, tuple):
        return bool(left.value == right.value)
    return same(left.value, right.value)


def _rank(source: Source) -> int | None:
    """The line's place in the short list, ``None`` when only "Show all" names it."""

    if source.unused:  # before the replaced values: a fixed recipe alone can fill the short list
        return -1
    if source.layer not in _SHORT_ORDER:
        return None
    if source.value is False and not source.was:  # a switch that is off and was never on
        return None
    if source.layer == APP and source.value is not True:  # the output folder
        return None
    return _SHORT_ORDER.index(source.layer)


def source_lines(
    maps: Sequence[Mapping[str, Source] | None], *, visible: bool = True, page: str = PC_PAGE
) -> SourceLines:
    """The lines for the previewed jobs, one map per job (``None``: its sources were not recorded).

    ``page`` is what the reader calls the Pipeline tab's settings: ``PHONE_PAGE`` on the phone."""

    known = [_with_size(sources) for sources in maps if sources is not None]
    if not known:
        return SourceLines((NOT_RECORDED,), (NOT_RECORDED,)) if maps else SourceLines()
    ranked: list[tuple[int, str]] = []
    full: list[str] = []
    quiet = 0
    for name in dict.fromkeys(name for sources in known for name in sources):
        found = [sources.get(name) for sources in known]
        first = next(source for source in found if source is not None)
        if all(source is not None and _agree(first, source) for source in found):
            line, rank = _line(name, first, visible, page), _rank(first)
        else:
            ranks = [rank for source in found if source and (rank := _rank(source)) is not None]
            line = f"{_LABELS.get(name, name)}: differs per picture"
            rank = min(ranks) if ranks else None
        full.append(line)
        if rank is not None:
            ranked.append((rank, line))
        elif first.value is not False:
            quiet += 1
    ranked.sort(key=lambda item: item[0])
    short = [line for _rank_, line in ranked[:SHORT_LINES]]
    if len(ranked) > SHORT_LINES:
        short.append(f"and {len(ranked) - SHORT_LINES} more")
    if quiet:
        more = " more" if short else ""
        noun, verb = ("setting", "comes") if quiet == 1 else ("settings", "come")
        short.append(
            f"{quiet}{more} {noun} {verb} from the pack, the program or the app's settings."
        )
    if missing := len(maps) - len(known):
        note = f"{missing} job{'' if missing == 1 else 's'}: source not recorded."
        short.append(note)
        full.append(note)
    return SourceLines(tuple(short), tuple(full))


__all__ = [
    "NOT_RECORDED",
    "PC_PAGE",
    "PHONE_PAGE",
    "SHORT_LINES",
    "SourceLines",
    "source_lines",
]
